import ast
import hashlib
import sys

import pytest


@pytest.fixture
def source_fingerprint():
    def fingerprint(node):
        # The stored fingerprints include empty AST fields, as on Python 3.12.
        options = {"show_empty": True} if sys.version_info >= (3, 13) else {}
        source = ast.dump(node, include_attributes=False, **options)
        return hashlib.sha256(source.encode()).hexdigest()

    return fingerprint
