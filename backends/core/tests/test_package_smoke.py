from memorywell_core import __version__


def test_core_package_importable() -> None:
    assert __version__ == "0.1.0"
