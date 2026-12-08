#!/usr/bin/env python3
"""
Setup script for Instagram MCP Server.
"""

from setuptools import find_packages, setup

with open("README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

# Keep npm/uvx installs lean: requirements.txt still lists optional/dev tools for
# local workflows, but install_requires should only pull runtime packages.
_DEV_OR_OPTIONAL_PREFIXES = (
    "pytest",
    "black",
    "isort",
    "flake8",
    "mypy",
    "bandit",
    "safety",
    "memory-profiler",
    "locust",
    "redis",  # optional cache backend
    "sqlalchemy",  # optional persistence
    "alembic",
)


def _is_runtime_requirement(line: str) -> bool:
    package = line.split("=", 1)[0].split(">", 1)[0].split("<", 1)[0].strip().lower()
    return not any(package.startswith(prefix) for prefix in _DEV_OR_OPTIONAL_PREFIXES)


with open("requirements.txt", "r", encoding="utf-8") as fh:
    requirements = [
        line.strip()
        for line in fh
        if line.strip()
        and not line.startswith("#")
        and _is_runtime_requirement(line.strip())
    ]

setup(
    # PyPI name `instagram-mcp-server` is taken by an unrelated project.
    # Publish this repo as `ig-mcp` (matches GitHub / npm scope).
    name="ig-mcp",
    version="1.0.0",
    author="José Luis Badano",
    author_email="",
    description="A Model Context Protocol server for Instagram API integration",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/jlbadano/ig-mcp",
    packages=find_packages(),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Topic :: Software Development :: Libraries :: Python Modules",
        "Topic :: Internet :: WWW/HTTP :: Dynamic Content",
        "Topic :: Communications :: Chat",
    ],
    python_requires=">=3.10",
    install_requires=requirements,
    extras_require={
        "dev": [
            "pytest>=7.0.0",
            "pytest-asyncio>=0.21.0",
            "pytest-cov>=4.0.0",
            "pytest-mock>=3.10.0",
            "pytest-benchmark>=4.0.0",
            "black>=23.0.0",
            "isort>=5.12.0",
            "pylint>=2.17.0",
            "mypy>=1.3.0",
            "bandit>=1.7.5",
            "safety>=2.3.0",
            "memory-profiler>=0.60.0",
            "locust>=2.15.0",
        ]
    },
    entry_points={
        "console_scripts": [
            "ig-mcp=src.instagram_mcp_server:cli",
            "instagram-mcp-server=src.instagram_mcp_server:cli",
        ],
    },
    include_package_data=True,
    package_data={
        "": ["*.md", "*.txt", "*.yml", "*.yaml", "*.json"],
    },
)
