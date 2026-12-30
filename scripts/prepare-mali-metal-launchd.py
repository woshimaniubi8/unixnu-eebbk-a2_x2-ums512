#!/usr/bin/env python3
"""Merge the owner GPU job and scoped UI renderer settings into xpc cache.

The original boot loader uses this merged cache, not a directory scan of newly
overlaid daemon plists. Preserve every previous service and all other keys.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import plistlib
import re
import subprocess
import zlib

ROOT=Path(__file__).resolve().parents[1]
LABEL='org.unixnu.bbk.mali-metal'
JOB_PATH='/System/Library/LaunchDaemons/'+LABEL+'.plist'
SPLASH_PATH='/System/Library/LaunchDaemons/com.apple.splashboardd.plist'
BASELINE_CANONICAL_SHA='ddec952be22294ab86f26cccaf4df2748cf8f0c60e2ab42ef2d3247058d70d8e'
STATS_ENV='VMG_NO_SHM_STATS'
# Legacy override values are recognized only so older generated candidates
# can be normalized back to the stock iconservicesagent launchd policy.
ICON_JOB='/System/Library/LaunchDaemons/com.apple.iconservices.iconservicesagent.plist'
ICON_ENV={
    'FORCE_SOFTWARE_RENDERER':'1',
    'CI_ENABLE_METAL_GPU':'0',
}
# Jobs that must be running before LaunchServices seeds its database:
# launchd otherwise only spawns them on demand, and the on-demand lookup
# path never reaches them on this port.
# Keep the container manager at its stock upcall setting. M309 showed that
# --kernel-upcall=no did not change the SpringBoard stall; the symbolicated
# main-thread stack instead waits for CFPreferences, and CPX@ is generic XPC
# wire framing rather than evidence of a container-manager request.
CONTAINER_JOB = '/System/Library/LaunchDaemons/com.apple.containermanagerd.plist'
LSD_JOB = '/System/Library/LaunchDaemons/com.apple.lsd.plist'
USERMANAGERD_JOB = '/System/Library/LaunchDaemons/com.apple.mobile.usermanagerd.plist'
USERMANAGERD_ORIGINAL_ARGS = ['/usr/libexec/usermanagerd', '-t', '15']
LSD_FORBIDDEN_INSERT_ENV = 'DYLD_INSERT_LIBRARIES'

FORCE_START_JOBS = [
    '/System/Library/LaunchDaemons/com.apple.mobile.installd.plist',
    '/System/Library/LaunchDaemons/com.apple.mobile_installation_proxy.plist',
    '/System/Library/LaunchDaemons/com.apple.installcoordinationd.plist',
    '/System/Library/LaunchDaemons/com.apple.appstored.plist',
    # M309: _SBSystemAppMain reads a Boolean through CFPreferences and waits
    # for the system cfprefsd. Its bootstrap lookup is visible, but no daemon
    # is exec'd; start this service before SpringBoard instead of relying on
    # the on-demand path that also failed for the installation daemons.
    '/System/Library/LaunchDaemons/com.apple.cfprefsd.xpc.daemon.system.plist',
    # usermanagerd resolves its Data disk node through DiskArbitration; the
    # daemon is in the cache but does not start on its own here, so the
    # lookup fails with FAILED TO FIND DISKNODE (m380).
    '/System/Library/LaunchDaemons/com.apple.diskarbitrationd.plist',
]

STATS_JOBS=('/System/Library/LaunchDaemons/com.apple.backboardd.plist',
            '/System/Library/LaunchDaemons/com.apple.SpringBoard.plist')

# M342: runningboardd already carries RunAtLoad and KeepAlive, yet launchd
# never execs it on this bring-up while backboardd (POSIXSpawnType
# Interactive) always starts.  Move it onto the same spawn path.
SPAWN_TYPE_REWRITES={
    '/System/Library/LaunchDaemons/com.apple.runningboardd.plist':('Adaptive','Interactive'),
}

# M344: xpcproxy maps the daemon but never execs it, and reports no error.
# Run a tiny signed launcher from the Data seed instead; it execs the daemon.
def array(text,name):
    match=re.search(r'(?s)\+    static const uint8_t '+name+r'\[(?:32)?\] = \{(.*?)\n\+    \};',text)
    if not match:raise ValueError('Missing cache array '+name)
    return bytes(int(x,16) for x in re.findall(r'0x([0-9a-f]{2})',match[1]))

def canonical(value):
    return hashlib.sha256(plistlib.dumps(value,fmt=plistlib.FMT_BINARY,sort_keys=True)).hexdigest()

def compress_cache(data):
    # Keep the standard zlib format; a smaller encoder hash workspace is
    # measurably better for this binary plist than zlib's default workspace.
    encoder=zlib.compressobj(9,zlib.DEFLATED,zlib.MAX_WBITS,7)
    packed=encoder.compress(data)+encoder.flush()
    if zlib.decompress(packed)!=data:raise ValueError('Cache compression roundtrip')
    return packed

def job():
    return plistlib.loads((ROOT/'drivers/SprdPlatform/userspace/mali-metal-job.plist').read_bytes())

def legacy_job():
    previous=job()
    previous['ProgramArguments']=['/private/var/ngpu/addons/native-metal-probe']
    previous.pop('StandardOutPath',None)
    previous.pop('StandardErrorPath',None)
    return previous

def validate(config,require_job):
    old=copy.deepcopy(config)
    entry=old['LaunchDaemons'].pop(JOB_PATH,None)
    old['LaunchDaemons'].pop(SPLASH_PATH,None)
    if require_job is True and entry!=job():raise ValueError('Owner Metal job differs or is absent')
    if require_job is False and entry is not None:raise ValueError('Owner Metal job requires a packaged probe')
    if entry is not None and entry!=job() and not (require_job is None and entry==legacy_job()):
        raise ValueError('Conflicting owner label')
    container = old['LaunchDaemons'].get(CONTAINER_JOB)
    if isinstance(container, dict):
        args = container.get('ProgramArguments') or []
        container['ProgramArguments'] = [
            '--kernel-upcall=yes' if a == '--kernel-upcall=no' else a for a in args]
    for job_path in FORCE_START_JOBS:
        entry = old['LaunchDaemons'].get(job_path)
        if isinstance(entry, dict):
            entry.pop('RunAtLoad', None)
    for job_path,(original,_replacement) in SPAWN_TYPE_REWRITES.items():
        entry = old['LaunchDaemons'].get(job_path)
        if isinstance(entry, dict):
            entry['POSIXSpawnType'] = original
    for path in STATS_JOBS:
        target=old['LaunchDaemons'][path]
        env=target.get('EnvironmentVariables',{})
        value=env.pop(STATS_ENV,None)
        if value not in (None,'1') or (require_job and value!='1'):
            raise ValueError('Unexpected Viva statistics environment policy')
        if 'EnvironmentVariables' in target and not env:
            del target['EnvironmentVariables']
    icon = old['LaunchDaemons'].get(ICON_JOB)
    if not isinstance(icon, dict):
        raise ValueError('Original iconservicesagent launchd job is missing')
    icon_env = icon.get('EnvironmentVariables', {})
    if not isinstance(icon_env, dict):
        raise ValueError('iconservicesagent environment policy is malformed')
    for key, value in ICON_ENV.items():
        observed = icon_env.pop(key, None)
        if observed not in (None, value) or (require_job and observed is not None):
            raise ValueError('Unexpected iconservicesagent renderer policy')
    lsd = old['LaunchDaemons'].get(LSD_JOB)
    if not isinstance(lsd, dict):
        raise ValueError('Original lsd launchd job is missing')
    lsd_env = lsd.get('EnvironmentVariables', {})
    if not isinstance(lsd_env, dict) or LSD_FORBIDDEN_INSERT_ENV in lsd_env:
        raise ValueError('lsd launchd job must not inject a library')
    usermanagerd = old['LaunchDaemons'].get(USERMANAGERD_JOB)
    if not isinstance(usermanagerd, dict):
        raise ValueError('Original usermanagerd launchd job is missing')
    if (usermanagerd.get('ProgramArguments') != USERMANAGERD_ORIGINAL_ARGS
            or 'Program' in usermanagerd or 'Disabled' in usermanagerd):
        raise ValueError('usermanagerd must retain its original launchd policy')
    if canonical(old)!=BASELINE_CANONICAL_SHA:raise ValueError('Unrelated system cache configuration changed')
    return old


def recount_patch(text):
    lines=text.splitlines(keepends=True)
    delta=0
    for i,line in enumerate(lines):
        if line.startswith('--- a/'):
            delta=0
        match=re.match(r'@@ -(\d+),\d+ \+\d+,\d+ @@(.*)',line)
        if not match:continue
        end=i+1
        while end<len(lines) and not lines[end].startswith(('@@ ','--- a/','diff --git ')):
            end+=1
        body=lines[i+1:end]
        before=sum(value.startswith((' ','-')) for value in body)
        after=sum(value.startswith((' ','+')) for value in body)
        start=int(match[1])
        lines[i]=f'@@ -{start},{before} +{start+delta},{after} @@{match[2]}\n'
        delta+=after-before
    return ''.join(lines)

def verified_cache(text,require_job=True):
    packed=array(text,'packed');raw=zlib.decompress(packed)
    if hashlib.sha256(raw).digest()!=array(text,'modified_sha'):raise ValueError('Cache digest mismatch')
    size=int(re.search(r'configuration_size = (\d+);',text)[1])
    if size!=len(raw):raise ValueError('Cache size mismatch')
    config=plistlib.loads(raw);validate(config,require_job)
    return packed,raw,config

def c_array(name,data,fixed=False):
    lines=['+    static const uint8_t '+name+('[32]' if fixed else '[]')+' = {']
    for i in range(0,len(data),16):lines.append('+\t'+', '.join('0x%02x'%b for b in data[i:i+16])+',')
    return '\n'.join([*lines,'+    };'])

def prepare(path, remove_job=False):
    before=path.read_text();raw=zlib.decompress(array(before,'packed'))
    if hashlib.sha256(raw).digest()!=array(before,'modified_sha'):raise ValueError('Previous cache pin mismatch')
    # Existing candidates may contain the exact probe job. Only normalization
    # accepts either state; final validation requires the requested state.
    config=plistlib.loads(raw);baseline=validate(config,None)
    desired=copy.deepcopy(config)
    desired['LaunchDaemons'].pop(SPLASH_PATH,None)
    if remove_job:
        # A kernel without the Metal addon has no executable for this job.
        desired['LaunchDaemons'].pop(JOB_PATH,None)
    else:
        desired['LaunchDaemons'][JOB_PATH]=job()
    container = desired['LaunchDaemons'].get(CONTAINER_JOB)
    if isinstance(container, dict):
        args = container.get('ProgramArguments') or []
        container['ProgramArguments'] = [
            '--kernel-upcall=yes' if a == '--kernel-upcall=no' else a for a in args]
    for job_path in FORCE_START_JOBS:
        entry = desired['LaunchDaemons'].get(job_path)
        if entry is not None:
            entry['RunAtLoad'] = True
    for job_path,(_original,replacement) in SPAWN_TYPE_REWRITES.items():
        entry = desired['LaunchDaemons'].get(job_path)
        if isinstance(entry, dict):
            entry['POSIXSpawnType'] = replacement
    for target in STATS_JOBS:
        # Viva's own opt-out prevents its optional Manager statistics page
        # from calling umask(0) inside Apple's restricted UI services.
        desired['LaunchDaemons'][target].setdefault('EnvironmentVariables',{})[STATS_ENV]='1'
    icon = desired['LaunchDaemons'].get(ICON_JOB)
    if not isinstance(icon, dict):
        raise ValueError('iconservicesagent launchd job is missing')
    icon_env = icon.get('EnvironmentVariables', {})
    if not isinstance(icon_env, dict):
        raise ValueError('iconservicesagent environment policy is malformed')
    for key in ICON_ENV:
        icon_env.pop(key, None)
    if desired==config:
        verified_cache(before,not remove_job);return dict(already_configured=True,sha256=hashlib.sha256(raw).hexdigest())
    config=desired
    validate(config,not remove_job)
    modified=plistlib.dumps(config,fmt=plistlib.FMT_BINARY,sort_keys=True)
    after=before
    for name,data,fixed in [('packed',compress_cache(modified),False),('modified_sha',hashlib.sha256(modified).digest(),True)]:
        pattern=r'(?s)\+    static const uint8_t '+name+r'\[(?:32)?\] = \{.*?\n\+    \};'
        after,count=re.subn(pattern,lambda _:c_array(name,data,fixed),after)
        if count!=1:raise ValueError('Ambiguous cache replacement')
    after,count=re.subn(r'configuration_size = '+str(len(raw))+r';','configuration_size = '+str(len(modified))+';',after)
    if count!=1:raise ValueError('Ambiguous cache extent')
    after=after.replace('+ * cache. Only the original SplashBoard job gains RunAtLoad; executable trust,\n+ * user clients, snapshot results and watchdog policy remain unchanged. */',
        '+ * cache. The existing SplashBoard warm-up and owned Mali Metal test remain;\n+ * two UI jobs opt out of optional Viva shared statistics. Trust and watchdog policy stay intact. */')
    after=after.replace('+ * cache. The existing SplashBoard warm-up and one owned Mali Metal test are\n+ * declared here; system jobs, executable trust and watchdog policy stay intact. */',
        '+ * cache. The existing SplashBoard warm-up and owned Mali Metal test remain;\n+ * two UI jobs opt out of optional Viva shared statistics. Trust and watchdog policy stay intact. */')
    after=recount_patch(after)
    verified_cache(after,not remove_job)
    if array(after,'original_sha')!=array(before,'original_sha'):raise ValueError('Original OS cache pin changed')
    with open(path, 'w', newline='\n') as _f: _f.write(after)
    subprocess.run(['git','apply','--numstat',str(path.resolve())],cwd=ROOT,check=True,capture_output=True)
    return dict(already_configured=False,original_system_jobs_preserved=len(baseline['LaunchDaemons']),
        job_path=JOB_PATH,before_sha256=hashlib.sha256(raw).hexdigest(),after_sha256=hashlib.sha256(modified).hexdigest(),
        before_bytes=len(raw),after_bytes=len(modified),source_patch_sha256=hashlib.sha256(path.read_bytes()).hexdigest())

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--patch',type=Path,default=ROOT/'patches/xnu/bbk-a2-splashboard-prewarm.patch')
    p.add_argument('--report',type=Path,required=True)
    p.add_argument('--remove-job',action='store_true',help='drop the cached owner Metal job when no matching addon probe is shipped')
    a=p.parse_args();record=prepare(a.patch,a.remove_job);a.report.write_text(json.dumps(record,indent=2)+'\n');print(json.dumps(record,indent=2))



