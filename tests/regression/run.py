#!/usr/bin/env python3
"""Run isolated manifest regressions. A missing prerequisite fails; it never skips.

Use `python3 -m tests.regression.run` when tests is importable, or execute this file.
"""
import sys

# operator.py in this directory must never shadow Python's standard operator.
if __package__ in (None,''):
    sys.path[0] = sys.path[0] + '/..'
    __package__ = 'regression'

import argparse
import hashlib
import importlib
import json
from pathlib import Path
import sys

from .runtime import Evidence,Harness,ROOT,load_releases
from .matrix import run_containers,run_databases


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('suite',choices=['list','build','container','database','migrations','operator','all'])
    p.add_argument('--evidence',type=Path,required=True)
    p.add_argument('--versions',nargs='+',help='version or flavor:version; defaults to every manifest release')
    p.add_argument('--backends',nargs='+',choices=['sqlite','mysql','mariadb','vitess','operator'],
                   default=['sqlite','mysql','mariadb','vitess','operator'])
    p.add_argument('--operator-backend',type=Path,help='Private Backend JSON from actual operator provisioning')
    p.add_argument('--reuse-images-from',type=Path,help='Verified prebuild provenance JSON; requires identical contexts and image IDs')
    p.add_argument('--keep-cluster',action='store_true')
    p.add_argument('--operator-cluster',default='')
    p.add_argument('--operator-source',type=Path)
    p.add_argument('--kind-node-image')
    return p


def expected_cases(args, releases):
    from .migrations import plan
    names = set()
    if args.suite in ('build','all'):
        names.update('build/'+r.flavor+'/'+r.version for r in releases)
    if args.suite in ('container','all'):
        names.update('container/'+r.flavor+'/'+r.version for r in releases)
    if args.suite in ('database','all'):
        names.update('database/'+r.version+'/'+k for r in releases if r.flavor=='tshock'
                     for k in args.backends if k!='sqlite')
    if args.suite in ('migrations','all'):
        for case in plan(releases,args.backends):
            if case['kind']=='upgrade':
                names.add('upgrade/{flavor}/{backend}/{source}-to-{destination}'.format(**case))
            else:
                names.add('backend-move/{version}/{source}-to-{destination}'.format(**case))
    if args.suite=='operator' or 'operator' in args.backends and args.suite in ('database','migrations','all'):
        names.add('operator-reconciliation')
        tshock = [r for r in releases if r.flavor=='tshock']
        vanilla = [r for r in releases if r.flavor=='vanilla']
        if tshock:
            names.update('chart-tshock-'+r.version for r in (tshock[0],tshock[-1]))
            names.add('chart-tshock-'+tshock[-1].version+'-bundled')
        if vanilla: names.add('chart-vanilla-'+vanilla[-1].version)
    return names


def verify_coverage(evidence, expected, args):
    passed = {r['name'] for r in evidence.results if r['status']=='pass'}
    missing = sorted(expected-passed)
    failed = [r['name'] for r in evidence.results if r['status']!='pass']
    complete = args.suite=='all' and not args.versions and set(args.backends)=={'sqlite','mysql','mariadb','vitess','operator'}
    evidence.artifact('coverage.json', {'scope':'complete' if complete else 'partial',
        'expected':len(expected),'passed':len(expected & passed),'missing':missing,'failed':failed})
    if missing or failed:
        raise AssertionError('Incomplete regression coverage: '+str({'missing':missing,'failed':failed}))


def main(argv=None):
    args = parser().parse_args(argv)
    releases = load_releases()
    if args.versions:
        keys = {r.version for r in releases}|{r.flavor+':'+r.version for r in releases}
        unknown = set(args.versions)-keys
        if unknown: raise ValueError('Unknown manifest versions: '+','.join(sorted(unknown)))
        releases = [r for r in releases if r.version in args.versions or r.flavor+':'+r.version in args.versions]
    evidence = Evidence(args.evidence)
    files = [ROOT/'versions.json']
    for directory in ('tests/regression','charts/terraria'):
        files.extend(p for p in (ROOT/directory).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    evidence.artifact('source-files.json',{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
                                          for p in sorted(files)})
    evidence.artifact('selection.json',{'suite':args.suite,'releases':[r.manifest for r in releases],
                                       'backends':args.backends,'complete_manifest':not args.versions})
    if args.suite == 'list':
        print(json.dumps([{'flavor':r.flavor,'version':r.version,'image':r.image} for r in releases],indent=2))
        return 0
    evidence.artifact('source-revision.json', {'revision':evidence.command('git','-C',str(ROOT),'rev-parse','HEAD').stdout.strip(),
                      'status':evidence.command('git','-C',str(ROOT),'status','--porcelain').stdout})
    expected = expected_cases(args, releases)
    evidence.artifact('expected-cases.json', sorted(expected))
    harness = Harness(evidence)
    operator = None
    try:
        if args.suite in ('build','all'):
            for release in releases: evidence.case('build/'+release.flavor+'/'+release.version,lambda r=release:harness.reuse_image(r,args.reuse_images_from) if args.reuse_images_from else harness.build(r))
        backend = None
        if args.operator_backend:
            raise ValueError('External backend descriptors are diagnostic only; provision an owned operator fixture for regression')
        requires_operator = 'operator' in args.backends and args.suite in ('database','migrations','all')
        if args.suite == 'operator' or requires_operator and backend is None:
            module = importlib.import_module('.operator',__package__)
            operator = module.run(harness,releases,args)
            backend = operator.backend
        if args.suite in ('container','all'): run_containers(harness,releases)
        if args.suite in ('database','all'): run_databases(harness,releases,args.backends,backend,
                          reset_operator=operator.reset_database if operator is not None else None)
        if args.suite in ('migrations','all'):
            module = importlib.import_module('.migrations',__package__)
            if backend is not None:
                from .fixtures import database
                def factory(h,kind):
                    if kind == 'operator':
                        if operator is not None: operator.reset_database()
                        return backend
                    return database(h,kind)
                args.database_factory = factory
            module.run(harness,releases,args)
        verify_coverage(evidence, expected, args)
        evidence.record('suite/'+args.suite,'pass',scope='selected shard' if args.versions else 'full manifest')
        return 0
    except Exception as error:
        evidence.record('suite/'+args.suite,'fail',error=str(error))
        try:
            verify_coverage(evidence,expected,args)
        except AssertionError:
            pass  # Preserve the triggering exception; coverage retains all missing cases.
        raise
    finally:
        harness.cleanup()
        if operator is not None and not args.keep_cluster: operator.close()


if __name__ == '__main__':
    raise SystemExit(main())
