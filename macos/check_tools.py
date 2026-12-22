"""Exercise the distributed command and Codex skill in a disposable home."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

def check_codex(codex, home, env, skill):
    # Query the local registry without starting a conversation or calling a model.
    import os
    import threading
    with subprocess.Popen([codex, 'app-server'], cwd=home, text=True,
                          env={**env, 'PATH': os.environ['PATH']},
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        timeout = threading.Timer(20, proc.kill)
        timeout.start()
        try:
            def request(number, method, params):
                print(json.dumps(dict(id=number, method=method, params=params)),
                      file=proc.stdin, flush=True)
                for line in proc.stdout:
                    response = json.loads(line)
                    if response.get('id') == number:
                        return response['result']
                raise RuntimeError('Codex did not respond')

            request(1, 'initialize', {'clientInfo': {'name': 'skill_check', 'version': '1'}})
            result = request(2, 'skills/list', {'cwds': [str(home)], 'forceReload': True})
            assert any(item['name'] == 'flocktrack-status' and item['enabled']
                       and Path(item['path']).samefile(skill/'SKILL.md')
                       for item in result['data'][0]['skills']), result['data'][0].get('errors')
            print('PASS Codex discovered the bundled skill')
        finally:
            proc.terminate()
            proc.wait()
            timeout.cancel()


app = Path(sys.argv[1]).resolve()
binary = app / 'Contents/MacOS/FlockTrack'
with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    env = dict(HOME=tmp, ZDOTDIR=tmp, CODEX_HOME=str(home/'.codex'),
               PATH='/usr/bin:/bin', FLOCK_RUNTIME_DIR=str(home/'runtime'),
               FLOCK_STATE_DIR=str(home/'state'))

    def run(*args, success=True):
        result = subprocess.run(args, cwd=tmp, env=env, capture_output=True,
                                text=True, timeout=30)
        assert (result.returncode == 0) == success, result
        return result.stdout

    rc = home/'.zshrc'
    original = b'# preserve user settings'
    rc.write_bytes(original)
    cli = home/'.local/bin/flocktrack'
    skill = home/'.codex/skills/flocktrack-status'
    run(binary, '--install-cli')
    assert cli.samefile(binary) and not skill.exists()
    output = run('/bin/zsh', '-ic', 'command -v flocktrack && flocktrack --list')
    command, data = output.split('\n', 1)
    assert Path(command).samefile(cli)
    json.loads(data)
    assert '--install-orca' in run(cli, '--help')
    for _ in range(2):
        run(cli, '--install-orca')
    assert rc.read_bytes().count(b'>>> FlockTrack CLI') == 1
    assert skill.is_symlink()
    for name in ('SKILL.md', 'agents/openai.yaml'):
        assert (skill/name).samefile(app/'Contents/Resources/skills/flocktrack-status'/name)
    assert run(cli, '--tools-status').count('已安装') == 2
    if codex := shutil.which('codex'):
        check_codex(codex, home, env, skill)
    else:
        print('SKIP Codex discovery (codex unavailable)')
    run(cli, '--uninstall-tools')
    assert not cli.is_symlink() and not skill.exists() and rc.read_bytes() == original
    skill.mkdir(parents=True, exist_ok=True)
    custom = skill/'SKILL.md'
    custom.write_text('custom skill')
    run(binary, '--install-orca', success=False)
    assert not cli.is_symlink()
    cli.symlink_to('/bin/echo')
    run(binary, '--install-cli', success=False)
    run(binary, '--uninstall-tools')
    assert custom.read_text() == 'custom skill' and cli.samefile('/bin/echo')
    assert rc.read_bytes() == original
    print('PASS zsh, CLI, skill, reinstall, uninstall and collision protection')
