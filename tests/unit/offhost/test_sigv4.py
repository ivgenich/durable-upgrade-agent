"""SigV4: the GET Object example from AWS's "Signature Calculations for the Authorization Header" page."""

from datetime import UTC, datetime

from ddra.offhost import sigv4


def test_the_aws_get_object_example_signs_the_same() -> None:
    headers = sigv4.sign(
        method="GET",
        host="examplebucket.s3.amazonaws.com",
        path="/test.txt",
        headers={"Range": "bytes=0-9"},
        payload_sha256=sigv4.EMPTY_SHA256,
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        when=datetime(2013, 5, 24, tzinfo=UTC),
    )
    assert headers["Authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )
    assert headers["x-amz-date"] == "20130524T000000Z"


def test_paths_are_encoded_once_with_slashes_kept() -> None:
    assert sigv4.uri_path("/bucket/a b/ddra-1.dump.enc") == "/bucket/a%20b/ddra-1.dump.enc"
