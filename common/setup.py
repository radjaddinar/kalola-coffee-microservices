from setuptools import setup

setup(
    name="kalola-common",
    version="1.0.0",
    description="Pustaka teknis bersama (log, trace, retry, circuit breaker, event)",
    packages=["kalola_common"],
    install_requires=["flask>=3.0", "requests>=2.31"],
)
