#!/usr/bin/env python3
"""Check Metal probe publication and preserve the prior system services."""
import copy
import importlib.util
from pathlib import Path
import tempfile

root=Path(__file__).resolve().parents[1]
s=importlib.util.spec_from_file_location('metal_cache',root/'scripts/prepare-mali-metal-launchd.py')
m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
s=importlib.util.spec_from_file_location('metal_addon',root/'scripts/make-mali-metal-addon.py')
addon=importlib.util.module_from_spec(s);s.loader.exec_module(addon)
patch=root/'patches/xnu/bbk-a2-splashboard-prewarm.patch'
original=patch.read_bytes()
with tempfile.TemporaryDirectory() as temporary:
    candidate=Path(temporary)/patch.name
    candidate.write_bytes(original)
    first=m.prepare(candidate)
    second=m.prepare(candidate)
    assert second['already_configured'] is True
    text=candidate.read_text()
    packed,raw,config=m.verified_cache(text)
    previous=m.validate(config,True)
    legacy=copy.deepcopy(config)
    legacy['LaunchDaemons'][m.JOB_PATH]=m.legacy_job()
    m.validate(legacy,None)
    try:m.validate(legacy,True)
    except ValueError:pass
    else:raise AssertionError('A legacy probe job with missing arguments was accepted as final')
    assert len(previous['LaunchDaemons'])==560 and len(config['LaunchDaemons'])==561
    assert '/System/Library/LaunchDaemons/com.apple.splashboardd.plist' not in config['LaunchDaemons']
    entry=config['LaunchDaemons'][m.JOB_PATH]
    assert entry['RunAtLoad'] is True and entry['LaunchOnlyOnce'] is True and entry['KeepAlive'] is False
    assert entry['ProgramArguments']==['/private/var/ngpu/addons/native-metal-probe',
        '/System/Library/Extensions/VivaMTLDriver.bundle',
        '/System/Library/Extensions/native-metal-probe.metallib']
    assert entry['StandardOutPath']==entry['StandardErrorPath']=='/dev/console'
    assert entry['LimitLoadToSessionType']=='System'
    for path in m.STATS_JOBS:
        assert config['LaunchDaemons'][path]['EnvironmentVariables'][m.STATS_ENV]=='1'
    icon=config['LaunchDaemons'][m.ICON_JOB]
    assert not any(key in icon.get('EnvironmentVariables', {}) for key in m.ICON_ENV)
    assert config['LaunchDaemons'][m.STATS_JOBS[1]]['EnvironmentVariables']['CA_ASSERT_MAIN_THREAD_TRANSACTIONS']=='1'

    usermanagerd=config['LaunchDaemons'][m.USERMANAGERD_JOB]
    assert usermanagerd['ProgramArguments']==m.USERMANAGERD_ORIGINAL_ARGS
    assert 'Program' not in usermanagerd and 'Disabled' not in usermanagerd
    assert config['LaunchDaemons'][m.LSD_JOB]['EnvironmentVariables']=={}

    def reject_tampering(change, message):
        tampered=copy.deepcopy(config)
        change(tampered)
        try:m.validate(tampered,True)
        except ValueError:pass
        else:raise AssertionError(message)

    reject_tampering(
        lambda c:c['LaunchDaemons'][m.USERMANAGERD_JOB].update(ProgramArguments=['/usr/bin/true']),
        'A usermanagerd executable replacement was accepted')
    reject_tampering(
        lambda c:c['LaunchDaemons'][m.USERMANAGERD_JOB].update(Disabled=True),
        'A disabled usermanagerd was accepted')
    reject_tampering(
        lambda c:c['LaunchDaemons'][m.USERMANAGERD_JOB].update(Program='/usr/bin/true'),
        'An alternate usermanagerd Program was accepted')
    reject_tampering(
        lambda c:c['LaunchDaemons'][m.LSD_JOB]['EnvironmentVariables'].update(
            {'DYLD_INSERT_LIBRARIES':'/usr/lib/bbk-skip-mcm.dylib'}),
        'The lsd MCM interposer was accepted')
    reject_tampering(
        lambda c:c['LaunchDaemons'][m.LSD_JOB]['EnvironmentVariables'].update(
            {'DYLD_INSERT_LIBRARIES':'/tmp/other.dylib'}),
        'An arbitrary lsd library injection was accepted')

    # Normal kernel builds ship no Metal addon. The removal path must be
    # idempotent and reject a cache that still contains its absent probe job.
    try:m.validate(config,False)
    except ValueError:pass
    else:raise AssertionError('A job was accepted without its addon probe')
    m.prepare(candidate,remove_job=True)
    assert m.prepare(candidate,remove_job=True)['already_configured'] is True
    _packed,_raw,no_probe=m.verified_cache(candidate.read_text(),False)
    assert m.JOB_PATH not in no_probe['LaunchDaemons']
    assert len(no_probe['LaunchDaemons'])==560
    try:m.validate(no_probe,True)
    except ValueError:pass
    else:raise AssertionError('A missing requested probe job was accepted')

# Check the actual plist against packaged records, including the mismatch that
# let older candidates launch native-metal-probe while shipping mali-user-probe.
for options in ({'cached_job':m.job()}, {'with_viva_probe':True}):
    files=addon.probe_files(b'signed-probe',b'shader',**options)
    encoded=addon.encode(files,lambda b:b+bytes(-len(b)%8))
    records=addon.decode(encoded)
    addon.validate_launchd_programs(records)
    for mutation in (
        [(n,mode,data) for n,mode,data in records if n!='addons/native-metal-probe'],
        [('addons/mali-user-probe' if n=='addons/native-metal-probe' else n,mode,data) for n,mode,data in records],
        [(n,0o644 if n=='addons/native-metal-probe' else mode,data) for n,mode,data in records],
    ):
        try:addon.validate_launchd_programs(mutation)
        except ValueError:pass
        else:raise AssertionError('A daemon without its packaged executable was accepted')
assert addon.probe_files(b'signed-probe',b'shader')==[]

assert patch.read_bytes()==original, 'The tracked patch was modified by the test'
print('PASS: probe job and packaged executable agree; no-addon caches omit the job; stock services and cache pins are preserved.')

