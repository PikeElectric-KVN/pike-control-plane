# Present so this tier imports as `evals.*`, matching `backend.*` next door.
# Without it the test module's package is the ambient one and `from .conftest
# import ...` has nothing to resolve against.
