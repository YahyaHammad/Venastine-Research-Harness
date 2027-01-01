import pytest

from core.reasoning import study, study_grading


def test_study_load_rejects_non_utf8_with_study_error(tmp_path):
    bad_yaml = tmp_path / "c.yaml"
    bad_yaml.write_bytes(b"name: caf\xe9\n")
    with pytest.raises(study.StudyError) as error:
        study.load(bad_yaml)
    assert str(bad_yaml) in str(error.value)
    assert "Save it as UTF-8" in str(error.value)


def test_read_grades_rejects_non_utf8_with_study_error(tmp_path):
    valid_yaml = tmp_path / "ok.yaml"
    valid_yaml.write_text(
        "name: ok\n"
        "arms: [pipeline]\n"
        "cases:\n"
        "  - id: c1\n"
        "    question: hello\n",
        encoding="utf-8",
    )
    st = study.load(valid_yaml)
    bad_csv = tmp_path / "grades.csv"
    bad_csv.write_bytes(b"code,case,note\nA1,c1,tr\xe8s bien\n")
    with pytest.raises(study.StudyError) as error:
        study_grading.read_grades(st, bad_csv)
    assert str(bad_csv) in str(error.value)
    assert "CSV UTF-8" in str(error.value)
