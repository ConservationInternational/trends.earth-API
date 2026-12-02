"""Public share provisioning without contacting AWS or changing live resources."""

import json
from unittest.mock import Mock

from botocore.exceptions import ClientError
import pytest

from scripts.setup import setup_public_shares_infrastructure as infrastructure


@pytest.fixture
def provisioner(monkeypatch):
    session = Mock()
    monkeypatch.setattr(infrastructure.boto3, "Session", Mock(return_value=session))
    instance = infrastructure.Provisioner(
        infrastructure.parse_args(["--environment", "staging", "--skip-github"])
    )
    instance.outputs["alb_dns"] = "origin.example.elb.amazonaws.com"
    instance.api_role = "api-role"
    return instance


@pytest.mark.parametrize("existing", [False, True])
def test_cdn_create_or_update_persists_outputs_and_uses_regional_certificate(
    provisioner, monkeypatch, existing
):
    provisioner.apply = True
    cfn = Mock()
    provisioner.session.client.return_value = cfn
    certificate = Mock(return_value="arn:aws:acm:us-east-1:123:certificate/viewer")
    monkeypatch.setattr(provisioner, "cdn_certificate", certificate)
    result = {
        "Stacks": [
            {
                "Outputs": [
                    {"OutputKey": "DistributionId", "OutputValue": "E123"},
                    {
                        "OutputKey": "DomainName",
                        "OutputValue": "example.cloudfront.net",
                    },
                ]
            }
        ]
    }
    missing = ClientError(
        {"Error": {"Code": "ValidationError", "Message": "does not exist"}},
        "DescribeStacks",
    )
    cfn.describe_stacks.side_effect = [result if existing else missing, result]
    provisioner.ensure_cdn()
    create_or_update = cfn.update_stack if existing else cfn.create_stack
    parameters = {
        item["ParameterKey"]: item["ParameterValue"]
        for item in create_or_update.call_args.kwargs["Parameters"]
    }
    assert parameters == {
        "ViewerHost": "viewer-staging.trends.earth",
        "AlbDomainName": "origin.example.elb.amazonaws.com",
        "CertificateArn": certificate.return_value,
        "ApiRoleName": "api-role",
    }
    cfn.get_waiter.return_value.wait.assert_called_once()
    assert provisioner.outputs["cdn_distribution"] == "E123"
    provisioner.ensure_dns()
    assert any("example.cloudfront.net" in step for step in provisioner.manual_steps)


def test_cdn_plan_does_not_create_certificates_or_deploy(provisioner):
    provisioner.ensure_cdn()
    provisioner.session.client.assert_not_called()


def test_pending_certificate_stops_before_cdn_deployment_and_explains_dns(
    provisioner, capsys
):
    provisioner.apply = True
    acm = Mock()
    provisioner.session.client.return_value = acm
    acm.get_paginator.return_value.paginate.return_value = [
        {"CertificateSummaryList": []}
    ]
    arn = "arn:aws:acm:us-east-1:123:certificate/viewer"
    acm.request_certificate.return_value = {"CertificateArn": arn}
    acm.describe_certificate.return_value = {
        "Certificate": {
            "Status": "PENDING_VALIDATION",
            "DomainValidationOptions": [
                {
                    "ResourceRecord": {
                        "Name": "_validation.viewer.example",
                        "Value": "_validation.acm.example",
                    }
                }
            ],
        }
    }
    with pytest.raises(SystemExit, match="Complete DNS validation"):
        provisioner.ensure_cdn()
    assert (
        "_validation.viewer.example CNAME _validation.acm.example"
        in capsys.readouterr().out
    )
    acm.create_stack.assert_not_called()


def test_cdn_existing_stack_no_changes_is_idempotent(provisioner, monkeypatch):
    provisioner.apply = True
    monkeypatch.setattr(provisioner, "cdn_certificate", lambda: "certificate")
    cfn = provisioner.session.client.return_value
    cfn.describe_stacks.return_value = {
        "Stacks": [
            {
                "Outputs": [
                    {"OutputKey": "DistributionId", "OutputValue": "E123"},
                    {
                        "OutputKey": "DomainName",
                        "OutputValue": "example.cloudfront.net",
                    },
                ]
            }
        ]
    }
    cfn.update_stack.side_effect = ClientError(
        {
            "Error": {
                "Code": "ValidationError",
                "Message": "No updates are to be performed",
            }
        },
        "UpdateStack",
    )
    provisioner.ensure_cdn()
    cfn.get_waiter.assert_not_called()
    assert provisioner.outputs["cdn_distribution"] == "E123"


@pytest.mark.parametrize(
    "names,valid",
    [
        (["viewer-staging.trends.earth"], True),
        (["*.trends.earth"], True),
        (["viewer.trends.earth"], False),
        (["*.earth"], False),
    ],
)
def test_issued_certificate_must_cover_the_viewer_host(provisioner, names, valid):
    arn = "arn:aws:acm:us-east-1:123:certificate/viewer"
    provisioner.args.cdn_certificate_arn = arn
    acm = provisioner.session.client.return_value
    acm.describe_certificate.return_value = {
        "Certificate": {"Status": "ISSUED", "SubjectAlternativeNames": names}
    }
    if valid:
        assert provisioner.cdn_certificate() == arn
    else:
        with pytest.raises(SystemExit, match="does not cover"):
            provisioner.cdn_certificate()


def test_tiler_environment_limits_branches_and_preserves_reviewers(provisioner):
    provisioner.apply = True
    environment = {
        "deployment_branch_policy": None,
        "protection_rules": [
            {"type": "wait_timer", "wait_timer": 5},
            {
                "type": "required_reviewers",
                "prevent_self_review": True,
                "reviewers": [{"type": "Team", "reviewer": {"id": 123}}],
            },
        ],
    }
    provisioner.gh = Mock(
        side_effect=[
            json.dumps(environment),
            "{}",
            '[{"branch_policies":[]}]',
            "{}",
            "{}",
        ]
    )
    provisioner.ensure_tiler_environment()
    calls = provisioner.gh.call_args_list
    settings = json.loads(calls[1].kwargs["stdin"])
    assert settings == {
        "deployment_branch_policy": {
            "protected_branches": False,
            "custom_branch_policies": True,
        },
        "wait_timer": 5,
        "prevent_self_review": True,
        "reviewers": [{"type": "Team", "id": 123}],
    }
    assert {json.loads(call.kwargs["stdin"])["name"] for call in calls[3:]} == {
        "develop",
        "staging",
    }


def test_tiler_environment_plan_does_not_query_unconfigured_branch_rules(provisioner):
    provisioner.gh = Mock(return_value='{"deployment_branch_policy":null}')
    provisioner.ensure_tiler_environment()
    provisioner.gh.assert_called_once()


@pytest.mark.parametrize(
    "policy", [{"type": "branch", "name": "*"}, {"type": "tag", "name": "staging"}]
)
def test_tiler_environment_rejects_untrusted_branch_or_tag_rules(provisioner, policy):
    provisioner.gh = Mock(
        side_effect=[
            '{"deployment_branch_policy":{"custom_branch_policies":true}}',
            json.dumps([{"branch_policies": [policy]}]),
        ]
    )
    with pytest.raises(SystemExit, match="Remove untrusted"):
        provisioner.ensure_tiler_environment()
    assert provisioner.gh.call_count == 2


def test_tiler_ci_role_uses_existing_stack_and_environment_bound_trust(
    provisioner, monkeypatch
):
    provisioner.apply = True
    provisioner.args.skip_github = False
    provisioner.account_id = "123456789012"
    stack_name = "trendsearth-public-viewer-tiler-staging"
    arn = f"arn:aws:lambda:us-east-1:123456789012:function:{stack_name}:live"
    renderer_role = "arn:aws:iam::123456789012:role/existing-renderer"
    cfn, renderer, iam = Mock(), Mock(), Mock()
    provisioner.session.client.side_effect = {
        "cloudformation": cfn,
        "lambda": renderer,
        "iam": iam,
    }.__getitem__
    parameters = {
        "ShareBucket": "shares",
        "SharePrefix": "public-shares",
        "ApiRoleName": "api-role",
        "KmsKeyArn": "",
    }
    cfn.describe_stacks.side_effect = [
        {
            "Stacks": [
                {
                    "Outputs": [
                        {"OutputKey": "RendererFunctionArn", "OutputValue": arn}
                    ],
                    "Parameters": [
                        {"ParameterKey": key, "ParameterValue": value}
                        for key, value in parameters.items()
                    ],
                }
            ]
        },
        {
            "Stacks": [
                {"Outputs": [{"OutputKey": "SourceBucket", "OutputValue": "artifacts"}]}
            ]
        },
    ]
    renderer.get_function.return_value = {
        "Code": {
            "ResolvedImageUri": "123456789012.dkr.ecr.us-east-1.amazonaws.com/renderer@sha256:abc"
        },
        "Configuration": {"Role": renderer_role},
    }
    monkeypatch.setattr(provisioner, "ensure_tiler_environment", Mock())
    monkeypatch.setattr(provisioner, "set_variable", Mock())
    provisioner.ensure_tiler_ci({})
    trust = json.loads(iam.update_assume_role_policy.call_args.kwargs["PolicyDocument"])
    conditions = trust["Statement"][0]["Condition"]["StringEquals"]
    assert conditions["token.actions.githubusercontent.com:sub"] == (
        "repo:ConservationInternational/trends.earth-API:environment:staging"
    )
    policy = json.loads(iam.put_role_policy.call_args.kwargs["PolicyDocument"])
    grants = {statement["Sid"]: statement for statement in policy["Statement"]}
    assert grants["PassOnlyExistingRendererRole"]["Resource"] == renderer_role
    assert grants["UpdateExistingRendererStack"]["Resource"].endswith(
        f"/{stack_name}/*"
    )
    assert grants["ReservedSmokeObjectsOnly"]["Resource"] == (
        "arn:aws:s3:::shares/public-shares/00000000-0000-4000-8000-000000000000/*.tif"
    )
    iam_actions = {
        action
        for statement in policy["Statement"]
        for action in (
            [statement["Action"]]
            if isinstance(statement["Action"], str)
            else statement["Action"]
        )
        if action.startswith("iam:")
    }
    assert iam_actions == {"iam:PassRole", "iam:GetRole", "iam:GetRolePolicy"}
    configured = dict(call.args for call in provisioner.set_variable.call_args_list)
    assert configured["PUBLIC_SHARES_TILER_IMAGE_REPOSITORY"].endswith("/renderer")
    assert configured["PUBLIC_SHARES_TILER_ARTIFACT_BUCKET"] == "artifacts"
    cfn.create_stack.assert_not_called()
    renderer.update_function_code.assert_not_called()


def test_tiler_ci_only_does_not_change_other_infrastructure(provisioner, monkeypatch):
    provisioner.args.tiler_ci_only = True
    for method in (
        "preflight",
        "ensure_bucket",
        "ensure_tiler",
        "ensure_cdn",
        "ensure_tiler_ci",
    ):
        monkeypatch.setattr(provisioner, method, Mock())
    monkeypatch.setattr(
        provisioner, "github_variables", Mock(return_value={"existing": "value"})
    )
    provisioner.execute()
    provisioner.ensure_tiler_ci.assert_called_once_with({"existing": "value"})
    provisioner.ensure_bucket.assert_not_called()
    provisioner.ensure_tiler.assert_not_called()
    provisioner.ensure_cdn.assert_not_called()
