"""The store contract against DynamoDB Local: the second non-offline tree (R61).

`tests/` runs `DynamoSessionStore` over an in-repo client double. That can
only show that the store and the double agree with each other. This tree runs
the same contract — `tests/dynamo_contract.py`, the very same class — through
`boto3` against DynamoDB Local, an implementation of DynamoDB that this
project did not write. It is a separate top-level tree, not a marker, because
`tests/` must pass with only the `dev` extra installed and `boto3` is not in
it.
"""
