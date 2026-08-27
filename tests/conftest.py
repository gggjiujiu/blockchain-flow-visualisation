from backend.labels.services import Labels


class _NoLabels(Labels):
    """Nothing is known about any address, so no label stops a trace and
    no node carries a name.

    What every test that is not about labels passes, so that none of them
    depend on whatever this machine's label cache happens to hold. It
    answers without any of the state the real one loads, so it does not
    build any."""

    def __init__(self):
        pass

    def get(self, address_sid):
        return None

    def prefetch(self, address_sids):
        return None


NO_LABELS = _NoLabels()
