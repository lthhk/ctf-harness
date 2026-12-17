import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rsa_factor_check import check


def test_factor():
    assert check(1000000038282000335575381)["factorable"] is True
