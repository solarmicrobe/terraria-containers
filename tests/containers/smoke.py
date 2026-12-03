#!/usr/bin/env python3
"""Exercise unattended world creation, readiness, save-on-stop, and persistent restart."""
import argparse
import json
import subprocess
import time
import uuid

def docker(*args,check=True):
    return subprocess.run(['docker',*args],check=check,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT).stdout

def wait_ready(name,timeout):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        state=json.loads(docker('inspect',name))[0]['State']
        logs=docker('logs','--since',state['StartedAt'],name)
        if not state['Running']:raise RuntimeError('Server exited before readiness:\n'+logs)
        # A listening socket alone precedes native-library initialization in 1.4.6.
        if 'Server started' in logs:return logs
        time.sleep(2)
    raise RuntimeError('Server readiness timeout:\n'+docker('logs',name))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--image',required=True)
    p.add_argument('--flavor',required=True,choices=['vanilla','tshock'])
    p.add_argument('--version',required=True)
    p.add_argument('--timeout',type=int,default=300)
    p.add_argument('--env',action='append',default=[],help='extra runtime environment for local diagnostic runs')
    args=p.parse_args()
    suffix=uuid.uuid4().hex[:10]
    name='terraria-smoke-'+suffix
    volume=name+'-data'
    docker('volume','create',volume)
    try:
        environment=[argument for value in args.env for argument in ('--env',value)]
        docker('run','-d','-i','--platform','linux/amd64','--cap-drop=ALL',
               '--security-opt=no-new-privileges:true','--name',name,'-v',volume+':/config',*environment,args.image,
               '-world','/config/worlds/smoke.wld','-autocreate','1','-worldname','smoke','-seed','smoke')
        logs=wait_ready(name,args.timeout)
        docker('stop','--time','45',name)
        state=json.loads(docker('inspect',name))[0]['State']
        if state['ExitCode']!=0:raise RuntimeError('Shutdown failed:\n'+docker('logs',name))
        docker('run','--rm','--entrypoint','python3','-v',volume+':/config',args.image,'-c',
               'from pathlib import Path; p=Path("/config/worlds/smoke.wld"); assert p.is_file() and p.stat().st_size>0, list(Path("/config").rglob("*"))')
        docker('start',name)
        wait_ready(name,args.timeout)
        docker('stop','--time','45',name)
        state=json.loads(docker('inspect',name))[0]['State']
        if state['ExitCode']!=0:raise RuntimeError('Restart shutdown failed:\n'+docker('logs',name))
        print(f'{args.flavor} {args.version}: created world, ready, saved, restarted, stopped cleanly')
    except Exception as error:
        if isinstance(error,subprocess.CalledProcessError):print(error.stdout)
        print(docker('logs',name,check=False))
        raise
    finally:
        docker('rm','-f',name,check=False)
        docker('volume','rm',volume,check=False)
if __name__=='__main__':main()
