import mpc_iml

import rhythm2set


def test_imports() -> None:
    assert rhythm2set.__version__ == "0.1.0"
    assert mpc_iml.__name__ == "mpc_iml"
