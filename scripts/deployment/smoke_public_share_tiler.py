#!/usr/bin/env python3
"""Verify the deployed private renderer against real S3 data before API rollout."""

import argparse
import base64
from contextlib import closing
import json
import math
from pathlib import Path
import tempfile
from urllib.parse import urlencode
import uuid

import boto3
from botocore.config import Config
import numpy
import rasterio
from rasterio.io import MemoryFile
from rasterio.shutil import copy as copy_raster
from rasterio.transform import from_bounds

# Reserved for CI; the deployment role cannot write other shares' objects.
SMOKE_SHARE_ID = "00000000-0000-4000-8000-000000000000"


def create_fixture(path):
    source = path.with_name("source.tif")
    values = numpy.ones((32, 32), dtype="uint8")
    values[:, 16:] = 2
    extent = 20037508.342789244
    with rasterio.open(
        source,
        "w",
        driver="GTiff",
        width=32,
        height=32,
        count=1,
        dtype="uint8",
        crs="EPSG:3857",
        nodata=0,
        transform=from_bounds(-extent, -extent, extent, extent, 32, 32),
    ) as dataset:
        dataset.write(values, 1)
    copy_raster(source, path, driver="COG")


def smoke_events(source):
    path = "/cog/tiles/WebMercatorQuad/0/0/0.png"
    query = {"url": source, "bidx": "1", "resampling": "nearest"}
    intervals = []
    lower = -3.4e38
    for value in range(256):
        upper = 3.4e38 if value == 255 else math.nextafter(value, math.inf)
        intervals.append([[lower, upper], "#00ff00" if value <= 1 else "#ff0000"])
        lower = upper
    yield {
        "version": "raster-tile-v1",
        "path": path,
        "query": {**query, "colormap": json.dumps(intervals, separators=(",", ":"))},
    }
    yield {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": urlencode(
            {**query, "colormap": '{"1":"#00ff00","2":"#ff0000"}'}
        ),
        "headers": {"host": "private-renderer"},
        "requestContext": {
            "http": {
                "method": "GET",
                "path": path,
                "sourceIp": "127.0.0.1",
                "protocol": "HTTP/1.1",
            }
        },
        "isBase64Encoded": False,
    }


def verify_response(result):
    with closing(result["Payload"]) as payload:
        raw = payload.read(4 * 1024**2 + 1)
    if (
        result.get("StatusCode") != 200
        or result.get("FunctionError")
        or len(raw) > 4 * 1024**2
    ):
        raise RuntimeError("Renderer invocation failed")
    response = json.loads(raw)
    headers = {key.lower(): value for key, value in response.get("headers", {}).items()}
    if (
        response.get("statusCode") != 200
        or response.get("isBase64Encoded") is not True
        or headers.get("content-type") != "image/png"
        or "content-encoding" in headers
    ):
        raise RuntimeError("Renderer rejected the API tile payload")
    tile = base64.b64decode(response["body"], validate=True)
    if len(tile) > 2 * 1024**2 or not tile.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError("Renderer did not return a bounded PNG")
    with MemoryFile(tile) as memory, memory.open() as dataset:
        if (dataset.width, dataset.height) != (256, 256):
            raise RuntimeError("Renderer returned unexpected tile dimensions")
        image = dataset.read()
    if image[:3, 128, 64].tolist() != [0, 255, 0] or image[:3, 128, 192].tolist() != [
        255,
        0,
        0,
    ]:
        raise RuntimeError("Renderer returned incorrect class colors")


def smoke_test(session, stack_name, function_arn):
    stack = session.client("cloudformation").describe_stacks(StackName=stack_name)[
        "Stacks"
    ][0]
    parameters = {
        item["ParameterKey"]: item["ParameterValue"] for item in stack["Parameters"]
    }
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}
    if outputs["RendererFunctionArn"] != function_arn:
        raise RuntimeError("Renderer alias does not match the API configuration")
    bucket = parameters["ShareBucket"]
    key = f"{parameters['SharePrefix']}/{SMOKE_SHARE_ID}/{uuid.uuid4()}.tif"
    s3 = session.client("s3")
    renderer = session.client(
        "lambda",
        config=Config(
            connect_timeout=3,
            read_timeout=35,
            retries={"total_max_attempts": 1},
        ),
    )
    with tempfile.TemporaryDirectory() as directory:
        fixture = Path(directory) / "fixture.tif"
        create_fixture(fixture)
        uploaded = s3.put_object(
            Bucket=bucket, Key=key, Body=fixture.read_bytes(), ContentType="image/tiff"
        )
        try:
            for event in smoke_events(f"s3://{bucket}/{key}"):
                result = renderer.invoke(
                    FunctionName=function_arn,
                    InvocationType="RequestResponse",
                    LogType="None",
                    Payload=json.dumps(event).encode(),
                )
                verify_response(result)
                print(f"Live renderer passed {event['version']} real-COG smoke test")
        finally:
            version = uploaded.get("VersionId")
            s3.delete_object(
                Bucket=bucket, Key=key, **({"VersionId": version} if version else {})
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stack-name", required=True)
    parser.add_argument("--function-arn", required=True)
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()
    smoke_test(
        boto3.Session(region_name=args.region), args.stack_name, args.function_arn
    )


if __name__ == "__main__":
    main()
