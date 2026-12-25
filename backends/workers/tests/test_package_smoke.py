from memorywell_workers import __version__


def test_workers_package_importable() -> None:
    assert __version__ == "0.1.0"
