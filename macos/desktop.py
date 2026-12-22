"""macOS application lifecycle for the bundled local server."""
import os
from pathlib import Path
import sys
from threading import Thread
import traceback

import AppKit as kit
from Foundation import NSObject, NSURL

from tool_install import ACTIONS, Integrations
import launcher
import live_status


def add_tools(menu, delegate):
    for index, title in enumerate(ACTIONS.values()):
        item = menu.addItemWithTitle_action_keyEquivalent_(title, 'manageTools:', '')
        item.setTag_(index)
        item.setTarget_(delegate)


class Delegate(NSObject):
    def applicationDockMenu_(self, sender):
        self.toolsMenu = kit.NSMenu.alloc().initWithTitle_('FlockTrack')
        add_tools(self.toolsMenu, self)
        return self.toolsMenu


    def openPage_(self, sender):
        kit.NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(self.url))

    def manageTools_(self, sender):
        action = list(ACTIONS)[sender.tag()]
        tools = Integrations()
        alert = kit.NSAlert.alloc().init()
        alert.setMessageText_(ACTIONS[action])
        if action == '--tools-status':
            alert.setInformativeText_(tools.status())
            alert.runModal()
            return
        if action == '--uninstall-tools':
            message = '移除本应用安装的命令、技能链接和 zsh 路径配置，保留工作进度。'
        else:
            message = f'为当前用户创建 {tools.cli}，并在 {tools.rc} 中添加可移除的 PATH 配置。'
            if action == '--install-orca':
                message += f'\n同时将 FlockTrack 使用说明链接到 {tools.skill}，供 Orca 中的 Codex 对话使用。'
        alert.setInformativeText_(message)
        alert.addButtonWithTitle_('继续')
        alert.addButtonWithTitle_('取消')
        if alert.runModal() != kit.NSAlertFirstButtonReturn:
            return
        result = kit.NSAlert.alloc().init()
        try:
            result.setInformativeText_(tools.run(action))
            result.setMessageText_('操作完成')
        except (ValueError, OSError) as exc:
            result.setMessageText_('操作未完成')
            result.setInformativeText_(str(exc))
        result.runModal()

    def applicationDidFinishLaunching_(self, notification):
        self.openPage_(None)

    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
        self.openPage_(None)
        return True

    def applicationWillTerminate_(self, notification):
        self.server.shutdown()
        live_status.unregister()


def run_desktop(server, url):
    app = kit.NSApplication.sharedApplication()
    app.setActivationPolicy_(kit.NSApplicationActivationPolicyRegular)
    delegate = Delegate.alloc().init()
    delegate.url = url
    delegate.server = server
    app.setDelegate_(delegate)
    bar = kit.NSMenu.alloc().init()
    menu = kit.NSMenu.alloc().initWithTitle_('FlockTrack')
    bar.addItemWithTitle_action_keyEquivalent_('FlockTrack', None, '').setSubmenu_(menu)
    menu.addItemWithTitle_action_keyEquivalent_('打开工作区', 'openPage:', 'o').setTarget_(delegate)
    menu.addItem_(kit.NSMenuItem.separatorItem())
    add_tools(menu, delegate)
    menu.addItem_(kit.NSMenuItem.separatorItem())
    menu.addItemWithTitle_action_keyEquivalent_('退出 FlockTrack', 'terminate:', 'q')
    app.setMainMenu_(bar)
    Thread(target=server.serve_forever, daemon=True).start()
    app.run()


if __name__ == '__main__':
    os.environ['PATH'] = os.pathsep.join([os.environ.get('PATH','/usr/bin:/bin'),
        str(Path.home()/'.local/bin'), '/opt/homebrew/bin', '/usr/local/bin'])
    if len(sys.argv) == 2 and sys.argv[1] in ACTIONS:
        try:
            print(Integrations().run(sys.argv[1]))
        except (ValueError, OSError) as exc:
            sys.exit(str(exc))
        sys.exit(0)
    try:
        launcher.main(desktop=run_desktop if len(sys.argv) == 1 else None)
    except Exception:
        if len(sys.argv) > 1:
            raise
        traceback.print_exc()
        alert = kit.NSAlert.alloc().init()
        alert.setMessageText_('FlockTrack 启动失败')
        alert.setInformativeText_(str(sys.exc_info()[1]))
        alert.runModal()
        raise
