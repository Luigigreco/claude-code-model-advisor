import model_router


def test_version() -> None:
    assert model_router.__version__ == "0.0.1"


def test_package_name() -> None:
    assert model_router.__name__ == "model_router"
