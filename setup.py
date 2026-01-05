"""
SIMNET Backup Agent - Setup Script
"""

from setuptools import setup, find_packages

with open("README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

setup(
    name="simnet-backup",
    version="1.0.0",
    author="SIMNET",
    author_email="support@simnet.cloud",
    description="KVM host-based backup solution using QEMU/libvirt Dirty Bitmaps",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/simnet/simnet-backup",
    packages=find_packages(),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: System Administrators",
        "License :: OSI Approved :: Apache Software License",
        "Operating System :: POSIX :: Linux",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Topic :: System :: Systems Administration",
        "Topic :: System :: Archiving :: Backup",
    ],
    python_requires=">=3.8",
    install_requires=[
        "requests>=2.25.0",
        "flask>=2.0.0",
    ],
    extras_require={
        "libvirt": ["libvirt-python>=8.0.0"],
        "nbd": ["libnbd>=1.10.0"],
        "dev": [
            "pytest>=7.0.0",
            "pytest-cov>=4.0.0",
            "black>=22.0.0",
            "flake8>=5.0.0",
            "mypy>=0.990",
        ],
    },
    entry_points={
        "console_scripts": [
            "simnet-backup=simnet_backup.cli:main",
            "simnet-backup-agent=simnet_backup.agent:main",
        ],
    },
    include_package_data=True,
    package_data={
        "simnet_backup": ["*.json"],
    },
)
