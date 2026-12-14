import envcfg


def settings(environ: dict[str, str]) -> dict[str, str]:
    return envcfg.load(environ, prefix="SHOP_")
