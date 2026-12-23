"""Builds the add-on: python build.py. Needs msgfmt, from GNU gettext."""

import pathlib
import shutil
import subprocess
import zipfile

VERSION = "0.2.1"
ROOT = pathlib.Path(__file__).parent


def main():
	if not shutil.which("msgfmt"):
		raise SystemExit("msgfmt (GNU gettext) was not found")
	output = ROOT / "dist" / f"easyRec-{VERSION}.nvda-addon"
	output.parent.mkdir(exist_ok=True)
	addon = ROOT / "addon"
	with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as bundle:
		manifest = (ROOT / "manifest.ini.in").read_text("utf-8").format(version=VERSION)
		bundle.writestr("manifest.ini", manifest)
		bundle.write(ROOT / "LICENSE", "LICENSE")
		for path in sorted(addon.rglob("*")):
			if path.is_dir() or "__pycache__" in path.parts:
				continue
			name = path.relative_to(addon)
			if path.suffix == ".po":
				compiled = output.parent / "nvda.mo"
				subprocess.run(["msgfmt", "--check", "-o", compiled, path], check=True)
				bundle.write(compiled, name.with_suffix(".mo"))
				compiled.unlink()
			else:
				bundle.write(path, name)
	print(output)


if __name__ == "__main__":
	main()
