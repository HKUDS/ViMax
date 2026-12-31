import json
from contextlib import nullcontext
from io import StringIO
from unittest.mock import patch

from main_cli import main


def test_plan_rejects_oversized_file_without_reading_to_eof(capsys):
    source = StringIO("文" * 500_000)
    with patch("pathlib.Path.open", return_value=nullcontext(source)), patch("main_cli.MCPJobs") as jobs:
        assert main(["plan", "novel2video", "--file", "novel.txt", "--confirm"]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "status": "error", "message": "Source must contain 1 to 200000 characters."
    }
    assert source.tell() == 200_001
    jobs.assert_not_called()


def test_plan_file_limit_counts_characters_not_bytes(tmp_path):
    path = tmp_path / "script.txt"
    source = "字" * 200_000
    path.write_text(source, encoding="utf-8")
    with patch("main_cli.MCPJobs") as jobs:
        jobs.return_value.start.return_value = {"status": "queued"}
        assert main(["plan", "script2video", "--file", str(path), "--confirm"]) == 0
        assert jobs.return_value.start.call_args.args[1]["source"] == source
