"""Manifest-driven fresh-start and persistent backend cases."""
from .fixtures import database, seed_state, snapshot_state, assert_snapshot


def fresh_start(harness, release, backend=None):
    volume = harness.volume()
    template = harness.load_world_template(release,volume) if backend else None
    game = harness.start_game(release,volume,backend,create=template is None)
    if release.flavor == 'tshock':
        expected = seed_state(harness,release,game,backend,volume)  # stops game
    else:
        harness.stop_game(game)
    identity = harness.world_identity(volume,release.image)
    # A new container without -autocreate proves the saved world can be loaded.
    restored = harness.start_game(release,volume,backend,create=False)
    harness.stop_game(restored)
    if harness.world_identity(volume,release.image) != identity:
        raise AssertionError('Logical world identity changed across restart')
    if release.flavor == 'tshock':
        assert_snapshot(expected,snapshot_state(harness,release,backend,volume))
    harness.save_world_template(release,restored)
    return {'world':identity,'image':release.image,
            'world_origin':'verified world-only template' if template else 'fresh generation',
            'template_sha256':template,
            'backend':backend.kind if backend else 'sqlite' if release.flavor=='tshock' else 'none'}


def run_containers(harness, releases):
    for release in releases:
        checkpoint = len(harness.resources)
        try:
            harness.evidence.case(f'container/{release.flavor}/{release.version}',
                                  lambda r=release:fresh_start(harness,r))
        finally:
            harness.cleanup_since(checkpoint)


def run_databases(harness, releases, kinds, operator_backend=None, reset_operator=None):
    for release in releases:
        if release.flavor != 'tshock': continue
        for kind in kinds:
            if kind == 'sqlite': continue  # covered in container matrix
            name = f'database/{release.version}/{kind}'
            def exercise(r=release,k=kind):
                if k == 'operator' and reset_operator is not None: reset_operator()
                backend = operator_backend if k == 'operator' else database(harness,k)
                if backend is None: raise RuntimeError('Actual operator backend is required; coverage is incomplete')
                return fresh_start(harness,r,backend)
            checkpoint = len(harness.resources)
            try:
                harness.evidence.case(name,exercise)
            finally:
                harness.cleanup_since(checkpoint)
