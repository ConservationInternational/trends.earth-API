import base64
import io
import json
from pathlib import Path
import subprocess
from unittest.mock import Mock
from urllib.parse import urlencode

import numpy
import pytest
from rasterio.io import MemoryFile
import yaml

from scripts.deployment import smoke_public_share_tiler as smoke

ROOT = Path(__file__).resolve().parents[3]


def tile_response(problem=None):
    image = numpy.zeros((3, 256, 256), dtype="uint8")
    image[1, :, :128] = 255
    image[0, :, 128:] = 255
    if problem == "colors":
        image[:] = 0
    with MemoryFile() as memory:
        with memory.open(
            driver="PNG", width=256, height=256, count=3, dtype="uint8"
        ) as dataset:
            dataset.write(image)
        tile = memory.read()
    envelope = {
        "statusCode": 400 if problem == "old_renderer" else 200,
        "headers": {"content-type": "image/png"},
        "isBase64Encoded": True,
        "body": base64.b64encode(tile).decode(),
    }
    return {
        "StatusCode": 200,
        "Payload": io.BytesIO(json.dumps(envelope).encode()),
        **({"FunctionError": "Unhandled"} if problem == "function_error" else {}),
    }


@pytest.mark.parametrize("problem", [None, "old_renderer", "colors", "function_error"])
def test_live_smoke_verifies_protocol_and_pixels_and_always_removes_fixture(problem):
    session = Mock()
    cfn, s3, renderer = Mock(), Mock(), Mock()
    session.client.side_effect = lambda name, **kwargs: {
        "cloudformation": cfn,
        "s3": s3,
        "lambda": renderer,
    }[name]
    cfn.describe_stacks.return_value = {
        "Stacks": [
            {
                "Outputs": [
                    {"OutputKey": "RendererFunctionArn", "OutputValue": "renderer:live"}
                ],
                "Parameters": [
                    {"ParameterKey": "ShareBucket", "ParameterValue": "shares"},
                    {"ParameterKey": "SharePrefix", "ParameterValue": "public-shares"},
                ],
            }
        ]
    }
    s3.put_object.return_value = {"VersionId": "uploaded-version"}
    renderer.invoke.side_effect = lambda **kwargs: tile_response(problem)
    if problem:
        with pytest.raises(RuntimeError, match="Renderer"):
            smoke.smoke_test(session, "stack", "renderer:live")
    else:
        smoke.smoke_test(session, "stack", "renderer:live")
        events = [
            json.loads(call.kwargs["Payload"])
            for call in renderer.invoke.call_args_list
        ]
        assert [event["version"] for event in events] == ["raster-tile-v1", "2.0"]
        assert len(urlencode(events[0]["query"])) > 8192
        assert len(urlencode(events[0]["query"])) <= 65536
    uploaded = s3.put_object.call_args.kwargs
    assert uploaded["Key"].startswith(f"public-shares/{smoke.SMOKE_SHARE_ID}/")
    with MemoryFile(uploaded["Body"]) as memory, memory.open() as dataset:
        assert dataset.tags(ns="IMAGE_STRUCTURE")["LAYOUT"] == "COG"
    s3.delete_object.assert_called_once_with(
        Bucket="shares", Key=uploaded["Key"], VersionId="uploaded-version"
    )


def test_api_workflows_gate_rollout_and_renderer_credentials_on_trusted_refs():
    workflows = ROOT / ".github" / "workflows"
    renderer = yaml.safe_load((workflows / "public-share-tiler.yml").read_text())
    guard = renderer["jobs"]["lambda-image"]["steps"][0]["run"]
    for environment, ref, expected in [
        ("production", "refs/heads/master", 0),
        ("staging", "refs/heads/develop", 0),
        ("staging", "refs/heads/staging", 0),
        ("production", "refs/heads/develop", 1),
        ("staging", "refs/heads/feature", 1),
        ("production", "refs/pull/42/merge", 1),
        ("production", "refs/tags/master", 1),
    ]:
        result = subprocess.run(  # noqa: S603
            ["/bin/bash", "-c", guard],
            env={"TARGET_ENVIRONMENT": environment, "GITHUB_REF": ref},
            capture_output=True,
            check=False,
        )
        assert result.returncode == expected, (environment, ref)
    assert renderer["jobs"]["deploy"]["if"] == "github.event_name != 'pull_request'"
    assert renderer["jobs"]["deploy"]["needs"] == "lambda-image"
    for environment in ("staging", "production"):
        workflow = yaml.safe_load(
            (workflows / f"codedeploy_{environment}.yml").read_text()
        )
        assert "renderer" in workflow["jobs"]["deploy"]["needs"]
        assert (
            workflow["jobs"]["renderer"]["uses"]
            == "./.github/workflows/public-share-tiler.yml"
        )
        assert workflow["jobs"]["renderer"]["with"]["environment"] == environment
        # PyYAML's YAML 1.1 loader interprets the GitHub "on" key as True.
        triggers = workflow.get("on", workflow.get(True))
        assert "cloud_functions/titiler_cogs/**" in triggers["push"]["paths"]
