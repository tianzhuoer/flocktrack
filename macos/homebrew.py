"""Build a source archive and a matching Homebrew tap from committed files."""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('version', help='Release version without v')
target = parser.add_mutually_exclusive_group(required=True)
target.add_argument('--github', metavar='OWNER/REPO', help='Release repository (tag vVERSION)')
target.add_argument('--local', action='store_true', help='Test with a local archive')
args = parser.parse_args()
version = args.version
if not re.fullmatch(r'\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?', version):
    parser.error('Expected a version such as 0.1.0-beta')
if args.github and not re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+', args.github):
    parser.error('Expected OWNER/REPO')

root = Path(__file__).resolve().parents[1]
out = root / ('build/brew-local' if args.local else 'dist/brew')
formula = out / 'homebrew-tap/Formula/flocktrack.rb'
formula.parent.mkdir(parents=True, exist_ok=True)
archive = out / f'flocktrack-{version}.tar.gz'
subprocess.run(['git', 'archive', '--format=tar.gz', f'--prefix=flocktrack-{version}/',
                '-o', archive, 'HEAD', 'LICENSE', '*.py', 'static', 'skills/flocktrack-status',
                'macos/flocktrack-brew', 'macos/requirements.lock'], cwd=root, check=True)
digest = sha256(archive.read_bytes()).hexdigest()
if args.github:
    homepage = f'https://github.com/{args.github}'
    url = f'{homepage}/releases/download/v{version}/{archive.name}'
else:
    url = archive.as_uri()
    homepage = out.as_uri() + '/'

formula.write_text(f'''class Flocktrack < Formula
  desc "Track individual birds across RAW photos and export crops"
  homepage "{homepage}"
  url "{url}"
  version "{version}"
  sha256 "{digest}"
  license "MIT"

  depends_on "uv"
  depends_on arch: :arm64
  depends_on macos: :sequoia

  def install
    libexec.install Dir["*.py"], "static", "skills", "LICENSE"
    runtime = File.readlines("macos/requirements.lock").reject do |line|
      line.start_with?("pyobjc", "pyinstaller", "altgraph", "macholib", "setuptools")
    end
    (libexec/"runtime.lock").write runtime.join
    script = File.read("macos/flocktrack-brew")
    script.gsub!("@ROOT@", opt_libexec.to_s)
    script.gsub!("@UV@", (Formula["uv"].opt_bin/"uv").to_s)
    script.gsub!("@HASH@", "{digest[:16]}")
    (bin/"flocktrack").write script
    chmod 0755, bin/"flocktrack"
  end

  def caveats
    <<~EOS
      Run flocktrack to open the browser workspace.
      First launch downloads Python 3.12 and dependencies using uv.
      Optional Codex skill: flocktrack --install-orca
      Remove the skill before uninstalling: flocktrack --uninstall-tools
    EOS
  end

  test do
    assert_match "flocktrack", shell_output("#{{bin}}/flocktrack --help")
  end
end
''')
print(archive, formula, sep='\n')
