"""Optional per-user integrations. The app bundle owns both code and skill files."""
import os
from pathlib import Path
import sys

START = b'# >>> FlockTrack CLI >>>'
BLOCK = b'''
# >>> FlockTrack CLI >>>
case ":${PATH}:" in
  *":$HOME/.local/bin:"*) ;;
  *) export PATH="$HOME/.local/bin:$PATH" ;;
esac
# <<< FlockTrack CLI <<<
'''
ACTIONS = {
    '--install-cli': '安装终端命令',
    '--install-orca': '安装终端命令与 Orca 技能',
    '--uninstall-tools': '移除命令与技能',
    '--tools-status': '检查命令与技能',
}


class Integrations:
    def __init__(self, binary=None, home=None):
        self.binary = Path(binary or sys.executable).resolve()
        self.home = Path(home or Path.home())
        self.cli = self.home / '.local/bin/flocktrack'
        self.rc = Path(os.environ.get('ZDOTDIR') or self.home) / '.zshrc'
        self.skill = Path(os.environ.get('CODEX_HOME') or self.home / '.codex') / 'skills/flocktrack-status'
        resources = self.binary.parents[1] / 'Resources/skills/flocktrack-status'
        self.links = {self.cli: self.binary, self.skill: resources}

    def available(self, path):
        if path in (self.cli, self.binary):
            return path.is_file()
        return all((path / name).is_file() for name in ('SKILL.md', 'agents/openai.yaml'))

    def owned(self, path):
        return path.is_symlink() and os.readlink(path) == str(self.links[path])

    def status(self):
        def state(path):
            if self.owned(path):
                return '已安装' if self.available(path) else '链接失效'
            return '已有其他安装，保留原样' if os.path.lexists(path) else '未安装'
        return '\n'.join(f'{state(path)}  {path}' for path in self.links)

    def profile(self):
        if self.rc.is_symlink() or (self.rc.exists() and not self.rc.is_file()):
            raise ValueError(f'{self.rc} 不是普通文件，未更改。请检查终端配置。')
        return self.rc.read_bytes() if self.rc.exists() else b''

    def install(self, with_skill):
        if str(self.binary).startswith('/Volumes/') or '/AppTranslocation/' in str(self.binary):
            raise ValueError('请先把 FlockTrack 拖到“应用程序”，再从那里打开并安装。')
        wanted = self.links if with_skill else {self.cli: self.binary}
        for path, source in wanted.items():
            if not self.available(source):
                raise ValueError(f'应用内缺少文件 {source.name}，请重新安装应用。')
            if os.path.lexists(path) and not self.owned(path):
                raise ValueError(f'{path} 已存在，未覆盖。请先检查已有安装。')
        profile = self.profile()
        if START in profile and BLOCK not in profile:
            raise ValueError('已有的 FlockTrack 终端配置被修改，未覆盖。')
        created = []
        try:
            for path, source in wanted.items():
                if not self.owned(path):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.symlink_to(source)
                    created.append(path)
            if BLOCK not in profile:
                with self.rc.open('ab') as stream:
                    stream.write(BLOCK)
        except OSError:
            for path in reversed(created):
                if self.owned(path):
                    path.unlink()
            raise
        message = '已安装。打开新的 zsh 终端窗口后运行 flocktrack --help。'
        if with_skill:
            message += '\n在 Orca 中新建 Codex 对话，询问“FlockTrack 当前打开了哪个目录？”'
        return message

    def remove(self):
        profile = self.profile()
        if self.owned(self.cli) and BLOCK in profile:
            with self.rc.open('r+b') as stream:
                stream.write(profile.replace(BLOCK, b'', 1))
                stream.truncate()
        for path in self.links:
            if self.owned(path):
                path.unlink()
        return '仅移除了本应用管理的链接和终端配置。照片、进度及其他安装均保留。\n'+self.status()

    def run(self, action):
        if action == '--tools-status':
            return self.status()
        if action == '--uninstall-tools':
            return self.remove()
        if action not in ('--install-cli', '--install-orca'):
            raise ValueError('未知安装操作')
        return self.install(action == '--install-orca')
