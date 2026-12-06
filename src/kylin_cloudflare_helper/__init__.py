from importlib.metadata import version

__version__ = version("kylin-cloudflare-helper")  # 唯一来源：pyproject.toml


def main() -> None:
    from .main import run

    run()
