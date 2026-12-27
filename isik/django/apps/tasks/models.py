"""
The tasks app's models module - its models are the project's own (`bases.AbstractTask`, `AbstractTaskRun`). Django
sends `post_migrate` only to an app with a models module, and the app mirrors its declared tasks on it.
"""
