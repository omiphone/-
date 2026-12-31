"""Build dist/Cube3D.exe from cube3d.py.

Usage:  python build_exe.py
Needs PyInstaller (pip install pyinstaller).  The --exclude-module list below
strips every PIL plugin / stdlib module the program never uses; the cut is
what takes the single-file exe from ~18 MB down to ~8.4 MB.
"""
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# PIL plugins and optional Pillow modules (cube3d only uses Image / ImageTk).
_PIL = (
    'PIL.AvifImagePlugin PIL.BlpImagePlugin PIL.BmpImagePlugin PIL.BufrStubImagePlugin '
    'PIL.CurImagePlugin PIL.DcxImagePlugin PIL.DdsImagePlugin PIL.EpsImagePlugin '
    'PIL.FitsImagePlugin PIL.FliImagePlugin PIL.FpxImagePlugin PIL.FtexImagePlugin '
    'PIL.GbrImagePlugin PIL.GifImagePlugin PIL.GribStubImagePlugin PIL.Hdf5StubImagePlugin '
    'PIL.IcnsImagePlugin PIL.IcoImagePlugin PIL.ImImagePlugin PIL.ImtImagePlugin '
    'PIL.IptcImagePlugin PIL.Jpeg2KImagePlugin PIL.JpegImagePlugin PIL.McIdasImagePlugin '
    'PIL.MicImagePlugin PIL.MpegImagePlugin PIL.MpoImagePlugin PIL.MspImagePlugin '
    'PIL.PalmImagePlugin PIL.PcdImagePlugin PIL.PcxImagePlugin PIL.PdfImagePlugin '
    'PIL.PixarImagePlugin PIL.PngImagePlugin PIL.PpmImagePlugin PIL.PsdImagePlugin '
    'PIL.QoiImagePlugin PIL.SgiImagePlugin PIL.SpiderImagePlugin PIL.SunImagePlugin '
    'PIL.TgaImagePlugin PIL.TiffImagePlugin PIL.WebPImagePlugin PIL.WmfImagePlugin '
    'PIL.XVThumbImagePlugin PIL.XbmImagePlugin PIL.XpmImagePlugin PIL._imagingft '
    'PIL._imagingcms PIL.ImageCms PIL.ImageShow PIL.ImageGrab PIL.ImageQt PIL.ImageMath '
    'PIL.ImageMorph PIL.ImageOps PIL.ImageStat PIL.ImageSequence PIL.ImageEnhance '
    'PIL.ImageFilter PIL.ImageChops PIL.ImagePath PIL.ImageDraw2 PIL.ImagePalette'
)

# stdlib modules / heavy third-party packages not reachable from cube3d.
# NOTE: do NOT exclude 'opcode' (dis needs it) and keep 'inspect' excluded so
# PyInstaller drops its rthook (which would otherwise pull zipfile back in).
_STDLIB = (
    'subprocess argparse calendar csv dataclasses decimal _decimal fractions getopt '
    'gettext glob gzip json numbers pathlib pickle pprint py_compile quopri shutil '
    'statistics tarfile tempfile zipfile _strptime datetime _pydatetime tracemalloc '
    'unicodedata stringprep _compat_pickle logging.handlers logging.config cmd code '
    'codeop pdb profile cProfile pstats timeit trace shelve dbm mailbox netrc ftplib '
    'imaplib poplib smtplib uu bz2 lzma ssl _ssl hashlib _hashlib _bz2 _lzma pyexpat '
    '_elementtree xml email http urllib unittest doctest pydoc pydoc_data lib2to3 '
    'sqlite3 asyncio multiprocessing concurrent xmlrpc distutils setuptools '
    'pkg_resources numpy pandas matplotlib scipy IPython pytest inspect'
)

EXCLUDES = _PIL.split() + _STDLIB.split()


def main() -> int:
    if not (ROOT / 'cube3d.py').is_file():
        print('cube3d.py not found next to build_exe.py', file=sys.stderr)
        return 1
    if importlib.util.find_spec('PyInstaller') is None:
        print('PyInstaller is missing: run  pip install pyinstaller', file=sys.stderr)
        return 1

    cmd = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
           '--onefile', '--windowed', '--name', 'Cube3D', '--optimize', '2',
           '--distpath', str(ROOT / 'dist'), '--workpath', str(ROOT / '_build'),
           '--specpath', str(ROOT / '_build')]
    for name in EXCLUDES:
        cmd += ['--exclude-module', name]
    cmd.append(str(ROOT / 'cube3d.py'))

    print('excluded modules:', len(EXCLUDES))
    rc = subprocess.call(cmd, cwd=str(ROOT))
    if rc != 0:
        return rc

    # Only keep the exe; drop the intermediate build dir.
    shutil.rmtree(ROOT / '_build', ignore_errors=True)
    exe = ROOT / 'dist' / 'Cube3D.exe'
    print(f'built {exe}  ({exe.stat().st_size:,} bytes)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
