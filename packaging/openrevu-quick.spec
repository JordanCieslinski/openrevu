# PyInstaller spec for the Qt Quick interface (PySide6), one folder. Build with:  pyinstaller packaging/openrevu-quick.spec
# The folder also holds OpenRevuMCP, the server Claude starts.
# It installs beside the classic application (openrevu.spec): other names, another bundle identifier.
import os
import re
import sys

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

root = os.path.abspath(os.path.join(SPECPATH, ".."))
with open(os.path.join(root, "openrevu", "__init__.py"), encoding="utf-8") as f:
    version = re.search(r'__version__ = "([^"]+)"', f.read()).group(1)

# PyInstaller's PySide6 hooks collect the Qt plugins and QML modules.
a = Analysis(
    [os.path.join(SPECPATH, "run_openrevu_quick.py")],
    pathex=[root],
    datas=[
        (os.path.join(root, "openrevu", "quick", "qml"), os.path.join("openrevu", "quick", "qml")),
        (os.path.join(root, "openrevu", "quick", "icon.png"), os.path.join("openrevu", "quick")),
        (os.path.join(root, "openrevu", "quick", "sample.pdf"), os.path.join("openrevu", "quick")),
        (os.path.join(root, "LICENSE"), "."),
        (os.path.join(root, "THIRD_PARTY_NOTICES.md"), "."),
    ],
    hiddenimports=["scipy.ndimage"],           # region fill (imported inside a function)
    # PyQt5 must stay out: PyInstaller follows imports inside functions and stops on two Qt bindings.
    excludes=["PyQt5", "tkinter", "matplotlib", "IPython", "pytest", "mcp", "mcp_types"],   # SDK: OpenRevuMCP only
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="OpenRevu Quick", console=False,
          icon=os.path.join(SPECPATH, "icon", "openrevu.icns" if sys.platform == "darwin" else "openrevu.ico"))

# The stdio server needs a console program: with console=False, Windows gives it no stdin or stdout.
# It loads neither Qt nor PyMuPDF. mcp.cli is left out: it needs packages that are not installed.
mcp = Analysis(
    [os.path.join(SPECPATH, "run_openrevu_mcp.py")],
    pathex=[root],
    datas=copy_metadata("mcp") + copy_metadata("mcp-types"),
    hiddenimports=collect_submodules("mcp", filter=lambda name: not name.startswith("mcp.cli"))
    + collect_submodules("mcp_types"),
    excludes=["PyQt5", "PySide6", "shiboken6", "pymupdf", "fitz", "numpy", "scipy", "tkinter", "matplotlib",
              "IPython", "pytest"],
)
mcp_exe = EXE(PYZ(mcp.pure), mcp.scripts, [], exclude_binaries=True, name="OpenRevuMCP", console=True)

# The window program comes last: COLLECT takes its console setting from the last EXE. Both land in Contents/MacOS
# of the app, and PyInstaller's ad-hoc signature covers them.
coll = COLLECT(mcp_exe, exe, a.binaries, a.datas, mcp.binaries, mcp.datas, name="OpenRevu Quick")
app = BUNDLE(coll, name="OpenRevu Quick.app", icon=os.path.join(SPECPATH, "icon", "openrevu.icns"),
             bundle_identifier="org.openrevu.OpenRevu.quick", version=version,
             info_plist={"CFBundleExecutable": "OpenRevu Quick", "NSHighResolutionCapable": True,
                         "CFBundleShortVersionString": version, "CFBundleVersion": version,
                         "NSRequiresAquaSystemAppearance": False,        # allow the dark appearance
                         "CFBundleDocumentTypes": [{"CFBundleTypeName": "PDF document", "CFBundleTypeRole": "Editor",
                                                    "LSHandlerRank": "Alternate",
                                                    "LSItemContentTypes": ["com.adobe.pdf"]},
                                                   # opened as a document and saved as a PDF
                                                   {"CFBundleTypeName": "Picture", "CFBundleTypeRole": "Viewer",
                                                    "LSHandlerRank": "Alternate",
                                                    "LSItemContentTypes": ["public.png", "public.jpeg", "public.tiff",
                                                                           "com.microsoft.bmp", "com.compuserve.gif",
                                                                           "org.webmproject.webp", "public.heic",
                                                                           "public.heif"]}]}) if sys.platform == "darwin" else None
