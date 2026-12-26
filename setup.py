from setuptools import setup, find_namespace_packages


setup(
    name='auto-threshold',
    version='0.1.0',
    packages=find_namespace_packages(include=['auto_threshold', 'auto_threshold.*']),
    python_requires='>=3.12',
    entry_points={
        "console_scripts": [
            "auto-threshold = auto_threshold.__main__:main",
        ]
    },
    scripts=[],
    install_requires=[
        'requests~=2.32',
        'jinja2~=3.1',
        
    ],
    package_data={
        "auto_threshold": ["templates/*.html"],
    },
    include_package_data=True,
    description='Automated analysis of sequencing runs with the threshold pipeline',
    url='https://github.com/BCCDC-PHL/auto-threshold',
    author='',
    author_email='',
    keywords=[],
    zip_safe=False
)
