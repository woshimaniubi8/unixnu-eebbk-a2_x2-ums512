#!/usr/bin/env python3
"""Check the cached Metal probe job and preserve all 561 prior services."""
import copy
import importlib.util
from pathlib import Path
import tempfile

root=Path(__file__).resolve().parents[1]
s=importlib.util.spec_from_file_location('metal_cache',root/'scripts/prepare-mali-metal-launchd.py')
m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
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
    assert len(previous['LaunchDaemons'])==560 and len(config['LaunchDaemons'])==561
    assert '/System/Library/LaunchDaemons/com.apple.splashboardd.plist' not in config['LaunchDaemons']
    entry=config['LaunchDaemons'][m.JOB_PATH]
    assert entry['RunAtLoad'] is True and entry['LaunchOnlyOnce'] is True and entry['KeepAlive'] is False
    assert entry['ProgramArguments']==['/private/var/ngpu/addons/native-metal-probe']
    assert entry['LimitLoadToSessionType']=='System'
    for path in m.STATS_JOBS:
        assert config['LaunchDaemons'][path]['EnvironmentVariables'][m.STATS_ENV]=='1'
    icon=config['LaunchDaemons'][m.ICON_JOB]
    assert icon['ProgramArguments']==['/System/Library/CoreServices/iconservicesagent']
    assert icon['EnvironmentVariables']==m.ICON_ENV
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

assert patch.read_bytes()==original, 'The tracked patch was modified by the test'
print('PASS: cache is idempotent; lsd and usermanagerd retain stock launchd policy; tampering is rejected; test used a temporary patch copy.')

