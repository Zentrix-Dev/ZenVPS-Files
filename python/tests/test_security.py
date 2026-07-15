"""Unit tests for zenvps.security."""

import pytest

from zenvps.security import (
    ValidationError,
    generate_password,
    generate_vps_id,
    generate_username,
    validate_cpu_cores,
    validate_disk_mb,
    validate_docker_image,
    validate_memory_mb,
    validate_port,
    validate_user_id,
    validate_username,
    validate_vps_id,
    safe_exec_args,
    assert_no_path_traversal,
    sanitize_for_log,
)


class TestDockerImage:
    def test_valid_default(self):
        assert validate_docker_image("ubuntu:22.04") == "ubuntu:22.04"

    def test_valid_with_registry(self):
        # allow_custom required for non-whitelisted
        assert validate_docker_image("gcr.io/project/img:tag", allow_custom=True) == "gcr.io/project/img:tag"

    def test_reject_custom_by_default(self):
        with pytest.raises(ValidationError):
            validate_docker_image("evil.example.com/img:tag")

    def test_reject_empty(self):
        with pytest.raises(ValidationError):
            validate_docker_image("")

    def test_reject_metacharacters(self):
        with pytest.raises(ValidationError):
            validate_docker_image("ubuntu;rm -rf /")


class TestVpsId:
    def test_valid(self):
        assert validate_vps_id("ABC12345") == "ABC12345"

    def test_reject_lowercase(self):
        with pytest.raises(ValidationError):
            validate_vps_id("abc12345")

    def test_reject_too_short(self):
        with pytest.raises(ValidationError):
            validate_vps_id("ABC1234")

    def test_accepts_ambiguous_chars_in_input(self):
        # The generator excludes 0/O/1/I to avoid read-aloud confusion,
        # but the validator accepts any 8-char alphanumeric so external
        # IDs (e.g. from older systems) still work.
        assert validate_vps_id("ABC12O45") == "ABC12O45"
        assert validate_vps_id("AB012345") == "AB012345"


class TestUsername:
    def test_valid(self):
        assert validate_username("ubuntu") == "ubuntu"

    def test_reject_reserved(self):
        with pytest.raises(ValidationError):
            validate_username("root")

    def test_reject_uppercase(self):
        with pytest.raises(ValidationError):
            validate_username("Ubuntu")


class TestPort:
    def test_valid(self):
        assert validate_port(8080) == 8080

    def test_reject_privileged(self):
        with pytest.raises(ValidationError):
            validate_port(80)

    def test_reject_out_of_range(self):
        with pytest.raises(ValidationError):
            validate_port(70000)


class TestSecrets:
    def test_vps_id_format(self):
        vid = generate_vps_id()
        assert len(vid) == 8
        assert all(c in "ABCDEFGHJKLMNPQRSTUVWXYZ23456789" for c in vid)

    def test_password_length(self):
        assert len(generate_password(20)) == 20

    def test_username_prefix(self):
        assert generate_username().startswith("u")
        assert len(generate_username()) == 7

    def test_password_uniqueness(self):
        # Not strictly a randomness test, just sanity
        passwords = {generate_password() for _ in range(100)}
        assert len(passwords) >= 99  # allow one collision in 100


class TestSafeExecArgs:
    def test_valid(self):
        assert safe_exec_args("docker", "run", "ubuntu:22.04") == ["docker", "run", "ubuntu:22.04"]

    def test_reject_semicolon(self):
        with pytest.raises(ValidationError):
            safe_exec_args("docker; rm -rf /")

    def test_reject_backticks(self):
        with pytest.raises(ValidationError):
            safe_exec_args("echo `whoami`")


class TestPathTraversal:
    def test_reject_dotdot(self):
        with pytest.raises(ValidationError):
            assert_no_path_traversal("../../etc/passwd")

    def test_reject_null_byte(self):
        with pytest.raises(ValidationError):
            assert_no_path_traversal("safe\x00name")

    def test_accept_normal(self):
        assert assert_no_path_traversal("/var/lib/zenvps/data.json") == "/var/lib/zenvps/data.json"


class TestSanitizeForLog:
    def test_strips_metachars(self):
        assert ";" not in sanitize_for_log("hello; rm -rf /")

    def test_truncates(self):
        s = sanitize_for_log("x" * 500, max_len=100)
        assert len(s) <= 103  # 100 + "..."


class TestResourceLimits:
    def test_memory_too_low(self):
        with pytest.raises(ValidationError):
            validate_memory_mb(64)

    def test_memory_too_high(self):
        with pytest.raises(ValidationError):
            validate_memory_mb(99999, maximum=8192)

    def test_cpu_zero(self):
        with pytest.raises(ValidationError):
            validate_cpu_cores(0)

    def test_disk_negative(self):
        with pytest.raises(ValidationError):
            validate_disk_mb(-1)
