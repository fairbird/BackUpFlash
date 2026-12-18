#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import print_function

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

if __package__ in (None, ""):
    sys.path.insert(0, "/usr/lib/enigma2/python")

from enigma import eConsoleAppContainer, eTimer, getDesktop
from Components.config import config
from Components.Label import Label
from Components.ProgressBar import ProgressBar
from Screens.Screen import Screen
from Screens.ChoiceBox import ChoiceBox
from Screens.MessageBox import MessageBox
from Screens.Standby import TryQuitMainloop

LOG_FILE = "/tmp/backupflash.log"
PLUGIN_FILE = os.path.abspath(__file__)

# These are the internal root filesystem targets used by the Dreambox OE
# machine configurations. Kernel installation is performed by the selected
# image's own kernel-image post-install script and flash-kernel utility.
DEVICE_LAYOUTS = {
    "dm520": {
        "kind": "ubi",
        "mtd_rootfs": 0,
        "mtd_kernel": 2,
        "ubi_volume": "dreambox-rootfs"
    },
    "dm7080": {
        "kind": "ext4",
        "rootfs": "/dev/mmcblk0p1"
    },
    "dm820": {
        "kind": "ext4",
        "rootfs": "/dev/mmcblk0p1"
    },
    "dm900": {
        "kind": "ext4",
        "rootfs": "/dev/mmcblk0p2"
    },
    "dm920": {
        "kind": "ext4",
        "rootfs": "/dev/mmcblk0p2"
    },
    "dreamone": {
        "kind": "ext4",
        "rootfs": "/dev/mmcblk0p7"
    },
    "dreamtwo": {
        "kind": "ext4",
        "rootfs": "/dev/mmcblk0p7"
    }
}

MODEL_ALIASES = {
    "dm520": ("dm520", "dm525"),
    "dm7080": ("dm7080", "dm7080hd"),
    "dm820": ("dm820", "dm820hd"),
    "dm900": ("dm900",),
    "dm920": ("dm920",),
    "dreamone": ("dreamone", "one"),
    "dreamtwo": ("dreamtwo", "two")
}


def _flashProgressSkin():
    try:
        desktop = getDesktop(0).size()
        screen_width = desktop.width()
        screen_height = desktop.height()
    except Exception:
        screen_width = 1280
        screen_height = 720

    panel_width = min(1180, max(600, int(screen_width * 0.60)))
    panel_height = min(330, max(220, int(screen_height * 0.30)))
    panel_x = (screen_width - panel_width) // 2
    panel_y = (screen_height - panel_height) // 2
    margin = max(28, int(panel_width * 0.045))

    title_size = max(29, min(46, int(screen_width / 40)))
    warning_size = max(19, min(31, int(screen_width / 62)))
    percent_size = max(22, min(34, int(screen_width / 49)))
    status_size = max(19, min(29, int(screen_width / 58)))

    title_y = panel_y + int(panel_height * 0.08)
    warning_y = panel_y + int(panel_height * 0.29)
    bar_y = panel_y + int(panel_height * 0.51)
    bar_height = max(25, int(panel_height * 0.14))
    percent_width = max(78, int(panel_width * 0.09))
    bar_width = panel_width - (margin * 2) - percent_width - 18
    status_y = panel_y + int(panel_height * 0.72)

    return """<screen name="FlashProgress" position="0,0" size="%(screen_width)d,%(screen_height)d" title="Flashing internal image" backgroundColor="#00000000" flags="wfNoBorder">
        <eLabel position="%(panel_x)d,%(panel_y)d" size="%(panel_width)d,%(panel_height)d" zPosition="1" backgroundColor="#16000000" />
        <eLabel position="%(panel_x)d,%(panel_y)d" size="%(panel_width)d,3" zPosition="5" backgroundColor="#ffffffff" />
        <eLabel position="%(panel_x)d,%(bottom_y)d" size="%(panel_width)d,3" zPosition="5" backgroundColor="#ffffffff" />
        <eLabel position="%(panel_x)d,%(panel_y)d" size="3,%(panel_height)d" zPosition="5" backgroundColor="#ffffffff" />
        <eLabel position="%(right_x)d,%(panel_y)d" size="3,%(panel_height)d" zPosition="5" backgroundColor="#ffffffff" />
        <widget name="title" position="%(content_x)d,%(title_y)d" size="%(content_width)d,%(title_height)d" zPosition="6" font="Regular;%(title_size)d" halign="center" valign="center" foregroundColor="#ffffffff" backgroundColor="#16000000" transparent="1" />
        <widget name="warning" position="%(content_x)d,%(warning_y)d" size="%(content_width)d,%(warning_height)d" zPosition="6" font="Regular;%(warning_size)d" halign="center" valign="center" foregroundColor="#ffffffff" backgroundColor="#16000000" transparent="1" />
        <widget name="progress" position="%(content_x)d,%(bar_y)d" size="%(bar_width)d,%(bar_height)d" zPosition="6" borderWidth="2" borderColor="#ffffffff" foregroundColor="#ffffff00" backgroundColor="#ff303030" />
        <widget name="percent" position="%(percent_x)d,%(bar_y)d" size="%(percent_width)d,%(bar_height)d" zPosition="6" font="Regular;%(percent_size)d" halign="right" valign="center" foregroundColor="#ffffff00" backgroundColor="#16000000" transparent="1" />
        <widget name="status" position="%(content_x)d,%(status_y)d" size="%(content_width)d,%(status_height)d" zPosition="6" font="Regular;%(status_size)d" halign="center" valign="center" foregroundColor="#ffffffff" backgroundColor="#16000000" transparent="1" />
    </screen>""" % {
        "screen_width": screen_width,
        "screen_height": screen_height,
        "panel_x": panel_x,
        "panel_y": panel_y,
        "panel_width": panel_width,
        "panel_height": panel_height,
        "bottom_y": panel_y + panel_height - 3,
        "right_x": panel_x + panel_width - 3,
        "content_x": panel_x + margin,
        "content_width": panel_width - (margin * 2),
        "title_y": title_y,
        "title_height": int(panel_height * 0.19),
        "warning_y": warning_y,
        "warning_height": int(panel_height * 0.15),
        "bar_y": bar_y,
        "bar_width": bar_width,
        "bar_height": bar_height,
        "percent_x": panel_x + margin + bar_width + 18,
        "percent_width": percent_width,
        "status_y": status_y,
        "status_height": int(panel_height * 0.17),
        "title_size": title_size,
        "warning_size": warning_size,
        "percent_size": percent_size,
        "status_size": status_size
    }


class FlashProgress(Screen):
    """Display a non-cancellable flashing overlay over the live television."""

    def __init__(self, session, command=None, finishedCallback=None, title=None):
        Screen.__init__(self, session)
        self.skin = _flashProgressSkin()
        self.session = session
        self.command = command or ""
        self.finishedCallback = finishedCallback
        self.finished = False
        self.progress_value = 2
        self.phase = "starting"
        self.extracting = False
        self.output_buffer = ""

        self["title"] = Label(title or _("Flashing Image ..."))
        self["warning"] = Label(_("Please wait, do not turn off the receiver!"))
        self["status"] = Label(_("Preparing internal flash..."))
        self["progress"] = ProgressBar()
        self["percent"] = Label("2%")
        self["progress"].setValue(self.progress_value)

        self.container = eConsoleAppContainer()
        try:
            self.container.appClosed.append(self.runFinished)
            self.container.dataAvail.append(self.dataAvail)
        except Exception:
            self.appClosed_conn = self.container.appClosed.connect(self.runFinished)
            self.dataAvail_conn = self.container.dataAvail.connect(self.dataAvail)

        self.timer = eTimer()
        try:
            self.timer.callback.append(self.updateProgress)
        except Exception:
            self.timer_conn = self.timer.timeout.connect(self.updateProgress)

        self.close_timer = eTimer()
        try:
            self.close_timer.callback.append(self.closeFinished)
        except Exception:
            self.close_timer_conn = self.close_timer.timeout.connect(self.closeFinished)

        self.onLayoutFinish.append(self.startRun)

    def startRun(self):
        if not self.command:
            self.runFinished(1)
            return
        self.timer.start(2000, True)
        if self.container.execute(self.command):
            self.runFinished(1)

    def _setProgress(self, value, status=None):
        value = max(self.progress_value, min(100, int(value)))
        self.progress_value = value
        self["progress"].setValue(value)
        self["percent"].setText("%d%%" % value)
        if status:
            self["status"].setText(status)

    def updateProgress(self):
        if self.finished:
            return

        if self.phase == "extracting" and self.progress_value < 85:
            self._setProgress(self.progress_value + 1)
        elif self.phase == "formatting" and self.progress_value < 32:
            self._setProgress(self.progress_value + 1)
        elif self.phase == "kernel" and self.progress_value < 97:
            self._setProgress(self.progress_value + 1)
        elif self.phase == "preparing" and self.progress_value < 18:
            self._setProgress(self.progress_value + 1)

        self.timer.start(2000, True)

    def _processOutputLine(self, line):
        line = line.strip()
        if not line:
            return

        if "Receiver model:" in line:
            self.phase = "preparing"
            self._setProgress(6, _("Checking receiver and image compatibility..."))
        elif "Source image:" in line or "Image type:" in line:
            self.phase = "preparing"
            self._setProgress(12, _("Preparing selected image..."))
        elif "Preparing internal rootfs partition:" in line:
            self.phase = "formatting"
            self._setProgress(20, _("Preparing internal flash partition..."))
        elif "Formatting internal rootfs partition:" in line:
            self.phase = "formatting"
            self._setProgress(25, _("Formatting internal root filesystem..."))
        elif "Preparing internal UBI rootfs volume" in line:
            self.phase = "formatting"
            self._setProgress(22, _("Preparing internal flash volume..."))
        elif "Extracting root filesystem" in line:
            self.phase = "extracting"
            self.extracting = True
            self._setProgress(38, _("Installing root filesystem..."))
        elif "Root filesystem extraction completed" in line:
            self.extracting = False
            self.phase = "kernel"
            self._setProgress(88, _("Installing internal kernel..."))
        elif "Installing internal kernel" in line:
            self.extracting = False
            self.phase = "kernel"
            self._setProgress(92, _("Installing internal kernel..."))
        elif "Internal flash installation completed successfully" in line:
            self.extracting = False
            self.phase = "complete"
            self._setProgress(99, _("Finishing and synchronizing flash..."))
        elif "FLASH ERROR:" in line:
            self["status"].setText(_("An error occurred. Finishing safely..."))

    def dataAvail(self, data):
        if not isinstance(data, str):
            data = data.decode("utf-8", "replace")
        self.output_buffer += data
        while "\n" in self.output_buffer:
            line, self.output_buffer = self.output_buffer.split("\n", 1)
            self._processOutputLine(line)

    def runFinished(self, retval):
        if self.finished:
            return
        self.finished = True
        self.timer.stop()
        if retval == 0:
            self._setProgress(100, _("Internal flash completed successfully."))
        else:
            self["status"].setText(_("Flashing failed. Please check the log."))
        if self.finishedCallback:
            self.finishedCallback(retval)
        self.close_timer.start(1200, True)

    def closeFinished(self):
        self.close_timer.stop()
        self.close()

    def close(self, *args):
        try:
            self.timer.stop()
            self.close_timer.stop()
        except Exception:
            pass
        try:
            self.appClosed_conn = None
            self.dataAvail_conn = None
        except Exception:
            try:
                self.container.appClosed.remove(self.runFinished)
                self.container.dataAvail.remove(self.dataAvail)
            except Exception:
                pass
        Screen.close(self, *args)


def _openMessage(session, message, message_type=MessageBox.TYPE_INFO):
    session.open(MessageBox, message, message_type, timeout=0)


def _getModel():
    try:
        with open("/proc/stb/info/model", "r") as model_file:
            model = model_file.read().strip().lower()
    except IOError:
        model = ""

    if model == "dm525":
        model = "dm520"
    elif model == "one":
        model = "dreamone"
    elif model == "two":
        model = "dreamtwo"
    elif model == "dm7080hd":
        model = "dm7080"
    elif model == "dm820hd":
        model = "dm820"

    if model not in DEVICE_LAYOUTS:
        raise ValueError(_("Unsupported or unidentified Dreambox model: %s") % (model or "unknown"))
    return model


def _normaliseName(name):
    name = name.replace("\\", "/")
    if name.startswith("/"):
        raise ValueError("Absolute paths are not allowed in the image archive.")
    parts = name.split("/")
    if ".." in parts:
        raise ValueError("Parent directory paths are not allowed in the image archive.")
    return "/".join([part for part in parts if part not in ("", ".")])


def _zipMemberForModel(image_path, model):
    try:
        archive = zipfile.ZipFile(image_path, "r")
    except Exception as error:
        raise ValueError(_("Unable to open ZIP image: %s") % str(error))

    candidates = []
    board_rootfs = None
    if model in ("dreamone", "dreamtwo"):
        board_rootfs = "rootfs-%s.tar.bz2" % ("one" if model == "dreamone" else "two")

    try:
        for info in archive.infolist():
            if info.filename.endswith("/"):
                continue
            name = info.filename.replace("\\", "/")
            basename = name.rsplit("/", 1)[-1].lower()
            if basename in ("rootfs.tar.xz", "rootfs.tar.bz2"):
                candidates.append((info, "tar_xz" if basename.endswith(".xz") else "tar_bz2"))
            elif board_rootfs and basename == board_rootfs.lower():
                candidates.append((info, "tar_bz2"))
    finally:
        archive.close()

    if not candidates:
        raise ValueError(_("The ZIP archive does not contain a supported rootfs image for %s.") % model)
    if len(candidates) != 1:
        raise ValueError(_("The ZIP archive contains more than one possible rootfs image. Please select an unambiguous image."))

    info, image_type = candidates[0]
    if info.file_size <= 0:
        raise ValueError(_("The selected rootfs image inside ZIP is empty."))

    member_model = None
    for part in info.filename.replace("\\", "/").split("/")[:-1]:
        value = part.strip().lower()
        if value in MODEL_ALIASES.get(model, ()):
            member_model = value
            break
        if model == "dreamone" and value == "one":
            member_model = value
            break
        if model == "dreamtwo" and value == "two":
            member_model = value
            break

    return info.filename, image_type, info.file_size, member_model


def _imageChoices(device_path):
    images = []
    try:
        names = os.listdir(device_path)
    except OSError:
        return images

    for name in names:
        lower = name.lower()
        if not lower.endswith((".xz", ".bz2", ".zip")):
            continue
        path = os.path.join(device_path, name)
        if os.path.isfile(path) and not os.path.islink(path):
            images.append((name, path))

    images.sort(key=lambda item: item[0].lower())
    return images


def FlashInternal(session, device_path=None):
    if not device_path:
        try:
            device_path = config.backupflashe.device_path.value
        except Exception:
            device_path = ""

    device_path = os.path.abspath(device_path) if device_path else ""
    if not device_path or not os.path.isdir(device_path):
        _openMessage(session, _("The selected image path is not available:\n%s") % device_path)
        return

    parent_dialog = getattr(session, "current_dialog", None)
    images = _imageChoices(device_path)
    if not images:
        message = _("No (xz) or (bz2) or (zip)\nimage was found in the selected path:\n%s") % device_path
        _openMessage(session, message)
        return

    session.openWithCallback(
        lambda selected: _imageSelected(session, device_path, selected, parent_dialog),
        ChoiceBox,
        title=_("Select image to flash"),
        list=images
    )


def _imageSelected(session, device_path, selected, parent_dialog=None):
    if not selected or len(selected) < 2:
        return

    image_path = os.path.abspath(selected[1])
    if not os.path.isfile(image_path) or os.path.islink(image_path):
        _openMessage(session, _("The selected image file is no longer available."))
        return

    try:
        model = _getModel()
        lower = image_path.lower()
        job = {
            "model": model,
            "image_path": image_path,
            "device_path": device_path,
            "image_type": "tar_xz" if lower.endswith(".xz") else "tar_bz2",
            "zip_member": None,
            "zip_model": None,
            "workdir": None
        }

        if lower.endswith(".zip"):
            member, image_type, member_size, member_model = _zipMemberForModel(image_path, model)
            job["image_type"] = image_type
            job["zip_member"] = member
            job["zip_model"] = member_model
            work_parent = os.path.dirname(image_path)
            free_space = _freeSpace(work_parent)
            if free_space < member_size + (128 * 1024 * 1024):
                raise ValueError(_("Not enough free space to extract the rootfs image temporarily. Required: %s MB.") % int((member_size + 1048575) / 1048576))
            workdir = tempfile.mkdtemp(prefix=".backupflash-flash-", dir=work_parent)
        else:
            workdir = tempfile.mkdtemp(prefix="backupflash-flash-")

        job["workdir"] = workdir
        job_path = os.path.join(workdir, "flash-job.json")
        with open(job_path, "w") as job_file:
            json.dump(job, job_file)

        marker = os.path.join(workdir, "flash-progress.marker")
        with open(marker, "w") as marker_file:
            marker_file.write("BackupFlash internal flash operation\n")

    except Exception as error:
        try:
            if "workdir" in locals() and workdir and os.path.basename(workdir).startswith((".backupflash-flash-", "backupflash-flash-")):
                shutil.rmtree(workdir, ignore_errors=True)
        except Exception:
            pass
        _openMessage(session, _("Unable to prepare the selected image:\n%s") % str(error), MessageBox.TYPE_ERROR)
        return

    confirm = _(
        "The selected image will replace the image in the internal flash.\n\n"
        "Device: %s\nImage: %s\n\n"
        "The internal root filesystem will be formatted or replaced.\n"
        "External storage and the original backup file will not be erased.\n\n"
        "Continue with flashing?"
    ) % (model.upper(), os.path.basename(image_path))

    session.openWithCallback(
        lambda answer: _startFlash(session, job, answer, parent_dialog),
        MessageBox,
        confirm,
        MessageBox.TYPE_YESNO,
        default=False,
        timeout=0
    )


def _startFlash(session, job, answer, parent_dialog=None):
    if not answer:
        _removeWorkdir(job.get("workdir"))
        return

    result = {"retval": None}

    def finished(retval):
        result["retval"] = retval

    def closed(*args):
        _removeWorkdir(job.get("workdir"))
        if result.get("retval") == 0:
            message = _("The image was successfully installed in the internal flash.\n\nDo you want to reboot now?")
            session.openWithCallback(lambda answer: _rebootAfterFlash(session, answer), MessageBox, message, MessageBox.TYPE_YESNO, default=False, timeout=0)
        else:
            message = _("Flashing failed. The internal image may be incomplete.\n\nPlease check /tmp/backupflash.log before rebooting.")
            _openMessage(session, message, MessageBox.TYPE_ERROR)

    python_name = "python3" if sys.version_info[0] >= 3 else "python"
    python_bin = _findBinary(python_name) or sys.executable or "/usr/bin/python"
    command = "%s %s --worker %s" % (
        _quote(python_bin),
        _quote(PLUGIN_FILE),
        _quote(os.path.join(job["workdir"], "flash-job.json"))
    )

    # Return to the live TV screen before opening the transparent progress overlay.
    if parent_dialog is not None:
        try:
            parent_dialog.close()
        except Exception:
            pass

    session.openWithCallback(
        closed,
        FlashProgress,
        title=_("Flashing internal image"),
        command=command,
        finishedCallback=finished
    )


def _rebootAfterFlash(session, answer):
    if answer:
        session.open(TryQuitMainloop, 2)


def _freeSpace(path):
    info = os.statvfs(path)
    return info.f_bavail * info.f_frsize


def _quote(value):
    value = str(value)
    return "'" + value.replace("'", "'\\''") + "'"


def _removeWorkdir(path):
    if not path:
        return
    path = os.path.abspath(path)
    name = os.path.basename(path)
    if not name.startswith((".backupflash-flash-", "backupflash-flash-")) or path in ("/", "/tmp"):
        return
    prefix = path.rstrip("/") + "/"
    for source, mountpoint in _readMounts():
        mountpoint = os.path.realpath(mountpoint)
        if mountpoint == path or mountpoint.startswith(prefix):
            return
    shutil.rmtree(path, ignore_errors=True)


def _writeLog(log, message):
    try:
        text = str(message)
        log.write(text + "\n")
        log.flush()
        try:
            sys.stdout.write(text + "\n")
            sys.stdout.flush()
        except Exception:
            pass
    except Exception:
        pass


def _run(command, log):
    _writeLog(log, "RUN: %s" % " ".join([str(x) for x in command]))
    result = subprocess.call(command, stdout=log, stderr=log)
    if result != 0:
        raise RuntimeError("Command failed (%s): %s" % (result, " ".join([str(x) for x in command])))


def _findBinary(name):
    paths = os.environ.get("PATH", "").split(os.pathsep)
    paths.extend(("/bin", "/sbin", "/usr/bin", "/usr/sbin"))
    for directory in paths:
        candidate = os.path.join(directory, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _decodeMountField(value):
    return value.replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")


def _readMounts():
    mounts = []
    try:
        with open("/proc/self/mounts", "r") as mount_file:
            for line in mount_file:
                fields = line.split()
                if len(fields) >= 2:
                    mounts.append((_decodeMountField(fields[0]), _decodeMountField(fields[1])))
    except IOError:
        pass
    return mounts


def _sameDevice(source, target):
    source = _decodeMountField(source)
    target = _decodeMountField(target)
    if source == target:
        return True
    if source.startswith("/dev/") and target.startswith("/dev/"):
        try:
            return os.path.realpath(source) == os.path.realpath(target)
        except Exception:
            return False
    if source.startswith("ubi") and target.startswith("ubi"):
        return source.split(":", 1)[-1] == target.split(":", 1)[-1]
    return False


def _ubiSourceMatches(source, layout):
    volume_name = layout.get("ubi_volume", "")
    source_name = source.rsplit("/", 1)[-1]
    match = re.match(r"^(ubi[0-9]+)(?::([^/]+)|_([0-9]+))$", source_name)
    if not match or not volume_name:
        return False

    ubi_name = match.group(1)
    expected_ubi = _ubiDeviceForMtd(layout.get("mtd_rootfs", -1))
    if not expected_ubi or ubi_name != expected_ubi:
        return False

    if match.group(2):
        return match.group(2) == volume_name

    volume_path = os.path.join("/sys/class/ubi", source_name, "name")
    try:
        with open(volume_path, "r") as volume_file:
            return volume_file.read().strip() == volume_name
    except Exception:
        return False


def _mountMatchesTarget(source, target, layout):
    if layout.get("kind") == "ubi":
        return _ubiSourceMatches(source, layout)
    return _sameDevice(source, target)


def _checkSourceNotTarget(image_path, layout):
    image_path = os.path.realpath(image_path)
    matching_mount = None
    for source, mountpoint in _readMounts():
        mountpoint = os.path.realpath(mountpoint)
        if image_path == mountpoint or image_path.startswith(mountpoint.rstrip("/") + "/"):
            if matching_mount is None or len(mountpoint) > len(matching_mount[1]):
                matching_mount = (source, mountpoint)
    if matching_mount and _mountMatchesTarget(matching_mount[0], layout.get("rootfs", ""), layout):
        raise RuntimeError("The selected backup file is stored on the internal rootfs being replaced. Move it to another storage device first.")


def _checkTargetUnused(target, model, layout, allow_unmount=False, log=None):
    mounts = _readMounts()
    for source, mountpoint in mounts:
        if _mountMatchesTarget(source, target, layout):
            if mountpoint == "/":
                raise RuntimeError("The running system uses the internal root filesystem. Flashing has been refused to protect the running image.")
            if not allow_unmount:
                raise RuntimeError("The internal root filesystem device is mounted at %s." % mountpoint)

    try:
        with open("/proc/cmdline", "r") as cmdline_file:
            cmdline = cmdline_file.read().split()
    except IOError:
        cmdline = []

    root_arg = ""
    for item in cmdline:
        if item.startswith("root="):
            root_arg = item[5:]
            break

    if root_arg:
        resolved_root = root_arg
        if root_arg.startswith("/dev/"):
            resolved_root = os.path.realpath(root_arg)
        if _sameDevice(resolved_root, target):
            raise RuntimeError("The running system uses the internal root filesystem. Flashing has been refused to protect the running image.")
        if layout["kind"] == "ubi" and root_arg.startswith("ubi"):
            raise RuntimeError("The running system uses the internal UBI root filesystem. Flashing has been refused.")

    if allow_unmount:
        matches = []
        for source, mountpoint in _readMounts():
            if _mountMatchesTarget(source, target, layout) and mountpoint != "/":
                matches.append(mountpoint)
        if matches:
            umount = _findBinary("umount")
            if not umount:
                raise RuntimeError("The umount utility is not available.")
            for mountpoint in sorted(set(matches), key=len, reverse=True):
                _run([umount, mountpoint], log or open(os.devnull, "w"))
            for source, mountpoint in _readMounts():
                if _mountMatchesTarget(source, target, layout):
                    raise RuntimeError("Unable to unmount the internal rootfs from %s." % mountpoint)


def _getMtdInfo():
    result = {}
    try:
        with open("/proc/mtd", "r") as mtd_file:
            for line in mtd_file:
                match = re.match(r"(mtd[0-9]+):\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+\"([^\"]+)\"", line.strip())
                if match:
                    result[match.group(1)] = {
                        "size": int(match.group(2), 16),
                        "erase": int(match.group(3), 16),
                        "name": match.group(4)
                    }
    except IOError:
        pass
    return result


def _ubiDeviceForMtd(mtd_number):
    base = "/sys/class/ubi"
    if not os.path.isdir(base):
        return None
    for name in os.listdir(base):
        if not re.match(r"^ubi[0-9]+$", name):
            continue
        value_path = os.path.join(base, name, "mtd_num")
        try:
            with open(value_path, "r") as value_file:
                if int(value_file.read().strip()) == mtd_number:
                    return name
        except Exception:
            continue
    return None


def _ubiVolume(ubi_name, volume_name):
    base = "/sys/class/ubi"
    if not os.path.isdir(base):
        return None
    prefix = ubi_name + "_"
    for name in os.listdir(base):
        if not name.startswith(prefix):
            continue
        value_path = os.path.join(base, name, "name")
        try:
            with open(value_path, "r") as value_file:
                if value_file.read().strip() == volume_name:
                    return name
        except Exception:
            continue
    return None


def _attachUbi(mtd_number, log):
    ubi_name = _ubiDeviceForMtd(mtd_number)
    if ubi_name:
        return ubi_name

    ubiattach = _findBinary("ubiattach")
    ubi_ctrl = "/dev/ubi_ctrl"
    if not ubiattach or not os.path.exists(ubi_ctrl):
        raise RuntimeError("UBI support tools or /dev/ubi_ctrl are missing.")

    _run([ubiattach, ubi_ctrl, "-m", str(mtd_number)], log)
    ubi_name = _ubiDeviceForMtd(mtd_number)
    if not ubi_name:
        raise RuntimeError("Unable to attach the internal rootfs MTD device to UBI.")
    return ubi_name


def _validateTarArchive(archive_path, compression, log):
    decoder_name = "xz" if compression == "tar_xz" else "bzip2"
    decoder = _findBinary(decoder_name)
    tar = _findBinary("tar")
    if not decoder or not tar:
        raise RuntimeError("Required archive utilities are missing: %s and tar." % decoder_name)

    members = {}
    decoder_process = subprocess.Popen([decoder, "-dc", archive_path], stdout=subprocess.PIPE, stderr=log)
    try:
        tar_process = subprocess.Popen([tar, "-tf", "-"], stdin=decoder_process.stdout, stdout=subprocess.PIPE, stderr=log)
    except Exception:
        decoder_process.stdout.close()
        decoder_process.wait()
        raise

    decoder_process.stdout.close()
    while True:
        line = tar_process.stdout.readline()
        if not line:
            break
        if not isinstance(line, str):
            line = line.decode("utf-8", "replace")
        line = line.rstrip("\r\n")
        if not line:
            continue
        normalized = _normaliseName(line)
        if normalized:
            members[normalized] = line

    tar_process.stdout.close()
    tar_result = tar_process.wait()
    decoder_result = decoder_process.wait()
    if tar_result != 0 or decoder_result != 0:
        raise RuntimeError("The selected compressed file is not a valid readable rootfs TAR archive.")

    postinst = None
    for candidate in (
        "var/lib/opkg/info/kernel-image.postinst",
        "var/lib/dpkg/info/kernel-image.postinst"
    ):
        if candidate in members:
            postinst = candidate
            break

    if not postinst:
        raise RuntimeError("The rootfs archive has no kernel-image post-install script. A complete internal flash cannot be guaranteed.")

    flash_kernel = None
    for candidate in ("usr/sbin/flash-kernel", "sbin/flash-kernel"):
        if candidate in members:
            flash_kernel = candidate
            break
    if not flash_kernel:
        raise RuntimeError("The selected image does not contain the Dreambox flash-kernel utility.")

    postinst_data = _readTarMember(archive_path, compression, members[postinst], log)
    boot_paths = re.findall(r"(/boot/[A-Za-z0-9._/+:-]+)", postinst_data)
    if not boot_paths:
        raise RuntimeError("The image kernel post-install script does not identify a kernel image in /boot.")

    for boot_path in boot_paths:
        member = boot_path.lstrip("/")
        if member not in members:
            raise RuntimeError("The kernel image referenced by the post-install script is missing: %s" % boot_path)

    return members, postinst


def _readTarMember(archive_path, compression, member_name, log):
    decoder_name = "xz" if compression == "tar_xz" else "bzip2"
    decoder = _findBinary(decoder_name)
    tar = _findBinary("tar")
    decoder_process = subprocess.Popen([decoder, "-dc", archive_path], stdout=subprocess.PIPE, stderr=log)
    reader = subprocess.Popen([tar, "-xOf", "-", member_name], stdin=decoder_process.stdout, stdout=subprocess.PIPE, stderr=log)
    decoder_process.stdout.close()
    data = reader.communicate()[0]
    reader_result = reader.returncode
    decoder_result = decoder_process.wait()
    if reader_result != 0 or decoder_result != 0:
        raise RuntimeError("Unable to read required file from rootfs archive: %s" % member_name)
    if not isinstance(data, str):
        data = data.decode("utf-8", "replace")
    return data


def _validateImageModel(archive_path, compression, members, model, zip_model, log):
    info_member = None
    for candidate in ("usr/lib/enigma.info", "etc/enigma.info"):
        if candidate in members:
            info_member = members[candidate]
            break

    values = {}
    if info_member:
        info_data = _readTarMember(archive_path, compression, info_member, log)
        for line in info_data.splitlines():
            match = re.match(r"\s*(machinebuild|machine|model|boxmodel|boxtype)\s*=\s*[\"']?([^\"'#\s]+)", line, re.I)
            if match:
                values[match.group(1).lower()] = match.group(2).strip().lower()

    expected = MODEL_ALIASES.get(model, (model,))
    if zip_model and zip_model not in expected:
        raise RuntimeError("The ZIP directory identifies a different receiver model: %s" % zip_model)

    primary = values.get("machinebuild") or values.get("machine")
    secondary = [values.get(key) for key in ("model", "boxmodel", "boxtype") if values.get(key)]

    if primary in expected:
        return

    if model in ("dreamone", "dreamtwo") and primary == "dms922x":
        board = "one" if model == "dreamone" else "two"
        if board in secondary or zip_model in expected:
            return
        raise RuntimeError("The image uses the DreamOne/Two platform but does not identify the correct board.")

    if primary:
        raise RuntimeError("Image machinebuild (%s) does not match this receiver (%s)." % (primary, model))

    if any(value in expected for value in secondary):
        return

    if zip_model in expected and all(value == "dms922x" for value in secondary):
        return

    raise RuntimeError("The image does not contain reliable receiver model metadata. Refusing to flash an unverified image.")


def _clearUbiRoot(root):
    if not os.path.ismount(root):
        raise RuntimeError("The UBI rootfs mount could not be confirmed; refusing to remove files.")
    for name in os.listdir(root):
        path = os.path.join(root, name)
        if os.path.islink(path) or not os.path.isdir(path):
            os.unlink(path)
        else:
            shutil.rmtree(path)


def _extractTarArchive(archive_path, compression, target_root, log):
    decoder_name = "xz" if compression == "tar_xz" else "bzip2"
    decoder = _findBinary(decoder_name)
    tar = _findBinary("tar")
    decoder_process = subprocess.Popen([decoder, "-dc", archive_path], stdout=subprocess.PIPE, stderr=log)
    extractor = subprocess.Popen([tar, "-xpf", "-", "-C", target_root], stdin=decoder_process.stdout, stdout=log, stderr=log)
    decoder_process.stdout.close()
    extract_result = extractor.wait()
    decode_result = decoder_process.wait()
    if extract_result != 0 or decode_result != 0:
        raise RuntimeError("Unable to extract the rootfs archive to the internal flash.")


def _bindTargetDirectories(target_root, log):
    mounted = []
    try:
        for source in ("/dev", "/proc", "/sys", "/run"):
            target = os.path.join(target_root, source.lstrip("/"))
            if os.path.islink(target):
                raise RuntimeError("Invalid symbolic-link mount target in the image: %s" % target)
            if not os.path.isdir(target):
                if os.path.lexists(target):
                    raise RuntimeError("Invalid mount target in the image: %s" % target)
                os.makedirs(target)
            mount = _findBinary("mount")
            if not mount:
                raise RuntimeError("The mount utility is not available.")
            _run([mount, "--bind", source, target], log)
            mounted.append(target)
    except Exception:
        _unbindTargetDirectories(mounted, log)
        raise
    return mounted


def _unbindTargetDirectories(mounted, log):
    umount = _findBinary("umount")
    for target in reversed(mounted):
        try:
            if umount:
                _run([umount, target], log)
        except Exception:
            _writeLog(log, "WARNING: Unable to unmount bind mount: %s" % target)


def _installKernelFromTarget(target_root, postinst, log):
    if not postinst:
        for candidate in (
            "var/lib/opkg/info/kernel-image.postinst",
            "var/lib/dpkg/info/kernel-image.postinst"
        ):
            if os.path.isfile(os.path.join(target_root, candidate)):
                postinst = candidate
                break
    if not postinst:
        raise RuntimeError("The extracted image does not contain a kernel-image post-install script.")

    shell = os.path.join(target_root, "bin/sh")
    if not os.path.isfile(shell):
        raise RuntimeError("The extracted image does not contain /bin/sh.")

    flash_kernel = None
    for candidate in ("usr/sbin/flash-kernel", "sbin/flash-kernel"):
        if os.path.isfile(os.path.join(target_root, candidate)):
            flash_kernel = candidate
            break
    if not flash_kernel:
        raise RuntimeError("The extracted image does not contain flash-kernel.")

    postinst_path = os.path.join(target_root, postinst)
    if not os.path.isfile(postinst_path):
        raise RuntimeError("The kernel-image post-install script is missing after extraction.")

    try:
        with open(postinst_path, "r") as postinst_file:
            postinst_data = postinst_file.read()
    except IOError:
        raise RuntimeError("Unable to read the kernel-image post-install script.")
    boot_paths = re.findall(r"(/boot/[A-Za-z0-9._/+:-]+)", postinst_data)
    if not boot_paths:
        raise RuntimeError("The kernel post-install script does not identify a kernel image in /boot.")
    for boot_path in boot_paths:
        if not os.path.exists(os.path.join(target_root, boot_path.lstrip("/"))):
            raise RuntimeError("The required kernel image is missing: %s" % boot_path)

    _writeLog(log, "Installing internal kernel...")
    mounted = []
    try:
        mounted = _bindTargetDirectories(target_root, log)
        chroot = _findBinary("chroot")
        if not chroot:
            raise RuntimeError("The chroot utility is not available.")
        _run([chroot, target_root, "/bin/sh", "/" + postinst, "configure"], log)
    finally:
        _unbindTargetDirectories(mounted, log)


def _prepareZipImage(job, log):
    source = job["image_path"]
    member = job.get("zip_member")
    if not member:
        raise RuntimeError("The selected ZIP archive does not identify a rootfs file.")

    payload = os.path.join(job["workdir"], "rootfs-image.bin" if job["image_type"] == "ubi" else "rootfs-image." + ("xz" if job["image_type"] == "tar_xz" else "bz2"))
    archive = zipfile.ZipFile(source, "r")
    source_file = None
    try:
        archive.getinfo(member)
        source_file = archive.open(member, "r")
        with open(payload, "wb") as target_file:
            shutil.copyfileobj(source_file, target_file, 1024 * 1024)
    finally:
        if source_file is not None:
            source_file.close()
        archive.close()

    if not os.path.isfile(payload) or os.path.getsize(payload) <= 0:
        raise RuntimeError("Unable to extract the rootfs payload from the ZIP archive.")
    return payload


def _mountExtRootfs(device, target_root, log):
    mkfs = _findBinary("mkfs.ext4")
    mount = _findBinary("mount")
    if not mkfs or not mount:
        raise RuntimeError("mkfs.ext4 or mount is not available on this image.")
    if not os.path.exists(device):
        raise RuntimeError("The internal rootfs partition was not found: %s" % device)
    if not stat.S_ISBLK(os.stat(device).st_mode):
        raise RuntimeError("The internal rootfs target is not a block device: %s" % device)

    _checkTargetUnused(device, "", {"kind": "ext4"}, allow_unmount=True, log=log)
    _writeLog(log, "Formatting internal rootfs partition: %s" % device)
    _run([mkfs, "-F", "-m", "0", device], log)
    _run([mount, "-t", "ext4", "-o", "rw,noatime", device, target_root], log)


def _mountUbiRootfs(layout, target_root, log):
    mtd_number = layout["mtd_rootfs"]
    mtd_info = _getMtdInfo()
    mtd_name = "mtd%d" % mtd_number
    if mtd_name not in mtd_info or mtd_info[mtd_name]["name"].lower() != "rootfs":
        raise RuntimeError("The expected internal MTD rootfs partition (%s) was not verified in /proc/mtd." % mtd_name)
    kernel_name = "mtd%d" % layout["mtd_kernel"]
    if kernel_name not in mtd_info or "kernel" not in mtd_info[kernel_name]["name"].lower():
        raise RuntimeError("The expected internal kernel MTD partition (%s) was not verified." % kernel_name)

    mtd_device = "/dev/%s" % mtd_name
    if not os.path.exists(mtd_device) or not stat.S_ISCHR(os.stat(mtd_device).st_mode):
        raise RuntimeError("The internal rootfs MTD device is not available: %s" % mtd_device)

    _checkTargetUnused("ubi0:%s" % layout["ubi_volume"], "dm520", layout, allow_unmount=True, log=log)

    ubi_name = _attachUbi(mtd_number, log)
    volume = _ubiVolume(ubi_name, layout["ubi_volume"])
    if not volume:
        raise RuntimeError("The internal UBI rootfs volume '%s' was not found." % layout["ubi_volume"])

    volume_source = "%s:%s" % (ubi_name, layout["ubi_volume"])
    for source, mountpoint in _readMounts():
        if _mountMatchesTarget(source, "ubi0:%s" % layout["ubi_volume"], layout):
            raise RuntimeError("The internal UBI rootfs is already mounted at %s." % mountpoint)

    mount = _findBinary("mount")
    if not mount:
        raise RuntimeError("The mount utility is not available.")
    _run([mount, "-t", "ubifs", volume_source, target_root], log)
    return volume_source


def _runWorker(job_path):
    log = open(LOG_FILE, "a")
    target_root = None
    target_mounted = False

    try:
        _writeLog(log, "\n========== BackupFlash internal flash ==========")
        with open(job_path, "r") as job_file:
            job = json.load(job_file)

        if os.geteuid() != 0:
            raise RuntimeError("The flash worker must run as root.")

        model = job.get("model")
        if model not in DEVICE_LAYOUTS:
            raise RuntimeError("Unsupported receiver model: %s" % model)
        layout = DEVICE_LAYOUTS[model]
        image_path = os.path.abspath(job.get("image_path", ""))
        image_type = job.get("image_type")
        workdir = os.path.abspath(job.get("workdir", ""))
        if not os.path.isfile(image_path) or not os.path.isdir(workdir):
            raise RuntimeError("The selected image or temporary work directory is unavailable.")
        if not os.path.basename(workdir).startswith((".backupflash-flash-", "backupflash-flash-")):
            raise RuntimeError("Invalid temporary working directory.")

        _writeLog(log, "Receiver model: %s" % model)
        _writeLog(log, "Source image: %s" % image_path)
        _writeLog(log, "Image type: %s" % image_type)

        if os.path.islink(image_path):
            raise RuntimeError("Symbolic-link image paths are not accepted.")
        _checkSourceNotTarget(image_path, layout)

        if image_path.lower().endswith(".zip"):
            archive_path = _prepareZipImage(job, log)
        else:
            archive_path = image_path

        if image_type not in ("tar_xz", "tar_bz2"):
            raise RuntimeError("The selected ZIP archive does not contain a supported compressed rootfs TAR image.")

        members, postinst = _validateTarArchive(archive_path, image_type, log)
        _validateImageModel(archive_path, image_type, members, model, job.get("zip_model"), log)

        target_root = os.path.join(workdir, "target-root")
        os.mkdir(target_root)

        if layout["kind"] == "ext4":
            rootfs_device = layout["rootfs"]
            _checkTargetUnused(rootfs_device, model, layout, allow_unmount=True, log=log)
            _writeLog(log, "Preparing internal rootfs partition: %s" % rootfs_device)
            _mountExtRootfs(rootfs_device, target_root, log)
            target_mounted = True
        else:
            _writeLog(log, "Preparing internal UBI rootfs volume.")
            _mountUbiRootfs(layout, target_root, log)
            target_mounted = True
            _clearUbiRoot(target_root)

        _writeLog(log, "Extracting root filesystem. Do not interrupt the receiver.")
        _extractTarArchive(archive_path, image_type, target_root, log)

        _writeLog(log, "Root filesystem extraction completed.")
        _installKernelFromTarget(target_root, postinst, log)
        sync = _findBinary("sync")
        if not sync:
            raise RuntimeError("The sync utility is not available.")
        _run([sync], log)
        _writeLog(log, "Internal flash installation completed successfully.")

        if target_mounted:
            umount = _findBinary("umount")
            if not umount:
                raise RuntimeError("The umount utility is not available.")
            _run([umount, target_root], log)
            target_mounted = False
        return 0

    except Exception as error:
        _writeLog(log, "FLASH ERROR: %s" % str(error))
        return 1

    finally:
        if target_mounted and target_root:
            try:
                umount = _findBinary("umount")
                if umount:
                    subprocess.call([umount, target_root], stdout=log, stderr=log)
            except Exception:
                pass
        try:
            log.close()
        except Exception:
            pass


def _workerMain():
    if len(sys.argv) != 3 or sys.argv[1] != "--worker":
        return 2
    return _runWorker(sys.argv[2])


if __name__ == "__main__":
    sys.exit(_workerMain())
