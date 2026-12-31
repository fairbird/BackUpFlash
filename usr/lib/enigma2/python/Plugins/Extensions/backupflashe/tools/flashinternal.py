#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import print_function

import errno
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
import zlib
import tarfile

if __package__ in (None, ""):
	sys.path.insert(0, "/usr/lib/enigma2/python")

_SCRIPT_ARGS = getattr(sys, "argv", ())
WORKER_MODE = len(_SCRIPT_ARGS) > 1 and _SCRIPT_ARGS[1] == "--worker"

if WORKER_MODE:
	# The worker runs in a separate Python process and must not import _enigma.
	class ChoiceBox(object):
		pass

	class MessageBox(object):
		TYPE_INFO = 0
		TYPE_ERROR = 1
		TYPE_YESNO = 2

	eConsoleAppContainer = None
	config = None
else:
	from enigma import eConsoleAppContainer
	from Components.config import config
	from Screens.ChoiceBox import ChoiceBox
	from Screens.MessageBox import MessageBox

if not WORKER_MODE:
	from Plugins.Extensions.backupflashe.tools.bftools import *
	boxtype = getboxtype()

try:
	_
except NameError:
	_ = lambda value: value

LOG_FILE = "/tmp/backupflash.log"
PLUGIN_FILE = os.path.abspath(__file__)
PLUGIN_DIR = os.path.dirname(os.path.dirname(PLUGIN_FILE))
OFGWRITE_BIN_DIR = os.path.join(PLUGIN_DIR, "bin")
MIN_TMP_FREE_BYTES = 300 * 1024 * 1024
MIN_ROOTFS_ARCHIVE_BYTES = 65 * 1024 * 1024
WORKSPACE_RESERVE_BYTES = 8 * 1024 * 1024
_ACTIVE_FLASH_WORKERS = []

# Models supported by the BackUpFlash internal flash worker.
# Partition targets are resolved from the running system at runtime.
SUPPORTED_MODELS = (
	"dm520",
	"dm7080",
	"dm820",
	"dm900",
	"dm920",
	"dreamone",
	"dreamtwo"
)

MODEL_ALIASES = {
	"dm520": ("dm520", "dm525"),
	"dm7080": ("dm7080", "dm7080hd"),
	"dm820": ("dm820", "dm820hd"),
	"dm900": ("dm900",),
	"dm920": ("dm920",),
	"dreamone": ("dreamone", "one"),
	"dreamtwo": ("dreamtwo", "two")
}

MULTIBOOT_BOOT_DEVICES = (
	"/dev/mmcblk0p1",
	"/dev/mmcblk1p1",
	"/dev/mmcblk0p3",
	"/dev/mmcblk0p4",
	"/dev/mtdblock2",
	"/dev/block/by-name/bootoptions",
	"/dev/block/by-name/others",
	"/dev/block/by-name/startup"
)


class FlashWorkerRunner(object):
	"""Run a flash worker without adding a second progress display."""

	def __init__(self, command, finishedCallback=None):
		self.command = command or ""
		self.finishedCallback = finishedCallback
		self.output_buffer = ""
		self.finished = False
		self.container = eConsoleAppContainer()
		try:
			self.container.appClosed.append(self.runFinished)
			self.container.dataAvail.append(self.dataAvail)
		except Exception:
			self.appClosed_conn = self.container.appClosed.connect(self.runFinished)
			self.dataAvail_conn = self.container.dataAvail.connect(self.dataAvail)

	def start(self):
		if not self.command:
			_appendDebug("GUI: flash worker received an empty command.")
			self.runFinished(1)
			return

		_appendDebug("GUI: starting flash worker without a plugin progress screen.")
		try:
			result = self.container.execute(self.command)
		except Exception as error:
			_appendDebug("GUI: flash worker launch raised: %s" % str(error))
			self.runFinished(1)
			return

		_appendDebug("GUI: container.execute returned: %s" % str(result))
		if result:
			self.runFinished(result)

	def dataAvail(self, data):
		if not isinstance(data, str):
			data = data.decode("utf-8", "replace")
		self.output_buffer += data
		while "\n" in self.output_buffer:
			line, self.output_buffer = self.output_buffer.split("\n", 1)
			if line.strip():
				logdata("flash_worker", line.rstrip())

	def runFinished(self, retval):
		if self.finished:
			return
		self.finished = True
		if self.output_buffer.strip():
			logdata("flash_worker", self.output_buffer.rstrip())
		self.output_buffer = ""
		_appendDebug("GUI: flash worker process exited with status %s" % str(retval))
		if self.finishedCallback:
			self.finishedCallback(retval)
		try:
			_ACTIVE_FLASH_WORKERS.remove(self)
		except ValueError:
			pass


def _openMessage(session, message, message_type=MessageBox.TYPE_INFO):
	session.open(MessageBox, message, message_type, timeout=0)


def _getModel():
	model = getboxtype()
	if not model:
		raise ValueError(_("Unable to identify the receiver model."))

	model = str(model).strip().lower()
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

	if model not in SUPPORTED_MODELS:
		raise ValueError(_("Unsupported receiver model: %s") % model)
	return model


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
		if value == model or value in MODEL_ALIASES.get(model, ()):
			member_model = value
			break
		if model == "dreamone" and value == "one":
			member_model = value
			break
		if model == "dreamtwo" and value == "two":
			member_model = value
			break

	return info.filename, image_type, info.file_size, member_model


def _zipKernelMember(image_path, rootfs_member):
	archive = zipfile.ZipFile(image_path, "r")
	try:
		rootfs_name = rootfs_member.replace("\\", "/")
		rootfs_parent = rootfs_name.rsplit("/", 1)[0] if "/" in rootfs_name else ""
		candidates = []
		for info in archive.infolist():
			if info.filename.endswith("/"):
				continue
			name = info.filename.replace("\\", "/")
			parent = name.rsplit("/", 1)[0] if "/" in name else ""
			basename = name.rsplit("/", 1)[-1].lower()
			if parent != rootfs_parent:
				continue
			if basename == "uimage" or (basename.startswith("kernel") and ".bin" in basename):
				if info.file_size > 0:
					candidates.append(info)

		if not candidates:
			return None

		exact = [item for item in candidates if item.filename.rsplit("/", 1)[-1].lower() == "kernel.bin"]
		if exact:
			candidates = exact
		if len(candidates) != 1:
			raise ValueError("The ZIP archive contains more than one kernel payload beside the rootfs archive.")
		return candidates[0].filename, candidates[0].file_size
	finally:
		archive.close()


def _findKernelFile(directory, model):
	try:
		names = os.listdir(directory)
	except OSError:
		return None

	candidates = []
	for name in names:
		lower = name.lower()
		if lower == "uimage" or (lower.startswith("kernel") and ".bin" in lower):
			path = os.path.join(directory, name)
			if os.path.isfile(path) and not os.path.islink(path) and os.path.getsize(path) > 0:
				candidates.append(path)

	if not candidates:
		return None

	exact = [path for path in candidates if os.path.basename(path).lower() == "kernel.bin"]
	if exact:
		candidates = exact
	if len(candidates) != 1:
		raise ValueError("More than one kernel payload was found beside the selected rootfs image.")
	if model in ("dm820", "dm7080") and os.path.basename(candidates[0]).lower() != "kernel.bin":
		raise ValueError("DM820/DM7080 require a raw kernel.bin file.")
	return candidates[0]


def _runTarStream(image_path, image_type, tar_arguments, log, output_path=None):
	decoder_name = {
		"tar_xz": "xz",
		"tar_bz2": "bzip2"
	}.get(image_type)
	if not decoder_name:
		raise RuntimeError("Unsupported TAR compression: %s" % image_type)

	decoder = _findBinary(decoder_name)
	tar = _findBinary("tar")
	if not decoder or not tar:
		raise RuntimeError("The TAR extraction utilities are not available.")

	decoder_process = subprocess.Popen(
		[decoder, "-dc", image_path],
		stdout=subprocess.PIPE,
		stderr=log
	)
	output_file = None
	tar_process = None

	try:
		if output_path:
			output_file = open(output_path, "wb")
			tar_process = subprocess.Popen(
				[tar] + tar_arguments,
				stdin=decoder_process.stdout,
				stdout=output_file,
				stderr=log
			)
			decoder_process.stdout.close()
			tar_result = tar_process.wait()
			output_file.close()
			output_file = None
			output = None
		else:
			tar_process = subprocess.Popen(
				[tar] + tar_arguments,
				stdin=decoder_process.stdout,
				stdout=subprocess.PIPE,
				stderr=log
			)
			decoder_process.stdout.close()
			output = tar_process.communicate()[0]
			tar_result = tar_process.returncode

		decoder_result = decoder_process.wait()

	finally:
		if output_file is not None:
			output_file.close()
		if decoder_process.poll() is None:
			decoder_process.wait()

	if tar_result != 0 or decoder_result != 0:
		raise RuntimeError(
			"Unable to read the TAR image (tar=%s, decoder=%s)." %
			(tar_result, decoder_result)
		)

	return output


def _normaliseTarMember(name):
	name = name.replace("\\", "/").lstrip("/")
	while name.startswith("./"):
		name = name[2:]
	return name.rstrip("/")


def _extractKernelFromTarball(image_path, image_type, workdir, log):
	decoder_name = {
		"tar_xz": "xz",
		"tar_bz2": "bzip2"
	}.get(image_type)

	if not decoder_name:
		raise RuntimeError("Unsupported TAR compression: %s" % image_type)

	decoder = _findBinary(decoder_name)
	if not decoder:
		raise RuntimeError("The %s utility is not available." % decoder_name)

	_writeLog(log, "PHASE: locating kernel image inside TAR archive (single decompression pass)")

	boot_dir = os.path.join(workdir, "kernel-boot")

	if os.path.lexists(boot_dir):
		if os.path.islink(boot_dir) or not os.path.isdir(boot_dir):
			raise RuntimeError("Invalid temporary kernel directory.")
		shutil.rmtree(boot_dir)

	os.makedirs(boot_dir)

	postinst_entries = []
	boot_files = {}
	boot_links = {}

	decoder_process = subprocess.Popen(
		[decoder, "-dc", image_path],
		stdout=subprocess.PIPE,
		stderr=log
	)

	archive = None

	try:
		archive = tarfile.open(
			fileobj=decoder_process.stdout,
			mode="r|"
		)

		for member in archive:
			name = _normaliseTarMember(member.name)

			if re.match(
				r"^var/lib/(?:opkg|dpkg)/info/kernel-image(?:-[^/]+)?\.postinst$",
				name
			):
				if member.isfile():
					source = archive.extractfile(member)
					if source:
						try:
							postinst_entries.append((name, source.read()))
						finally:
							source.close()

			if not name.startswith("boot/"):
				continue

			relative = name[5:]
			parts = relative.split("/")

			if not relative or any(part in ("", ".", "..") for part in parts):
				continue

			if member.isfile():
				source = archive.extractfile(member)
				if source is None:
					continue

				destination = os.path.join(boot_dir, *parts)
				parent = os.path.dirname(destination)

				if not os.path.isdir(parent):
					os.makedirs(parent)

				try:
					output = open(destination, "wb")
					try:
						shutil.copyfileobj(source, output, 1024 * 1024)
					finally:
						output.close()
				finally:
					source.close()

				boot_files[name] = destination

			elif member.issym() or member.islnk():
				boot_links[name] = (member.linkname, member.issym())

		archive.close()
		archive = None

		while decoder_process.stdout.read(1024 * 1024):
			pass

		decoder_process.stdout.close()
		decoder_result = decoder_process.wait()

	except Exception:
		if archive is not None:
			try:
				archive.close()
			except Exception:
				pass

		try:
			decoder_process.stdout.close()
		except Exception:
			pass

		if decoder_process.poll() is None:
			decoder_process.wait()

		raise

	if decoder_result != 0:
		raise RuntimeError("The TAR decompression failed (exit=%s)." % decoder_result)

	if not postinst_entries:
		raise RuntimeError("The TAR image does not contain kernel-image.postinst.")

	selected_scripts = []

	for expected in (
		"var/lib/dpkg/info/kernel-image.postinst",
		"var/lib/opkg/info/kernel-image.postinst"
	):
		matches = [
			entry for entry in postinst_entries
			if entry[0] == expected
		]
		if matches:
			selected_scripts = matches
			break

	if not selected_scripts:
		selected_scripts = postinst_entries

	identified_scripts = []

	for script_name, postinst_data in selected_scripts:
		if not isinstance(postinst_data, str):
			postinst_data = postinst_data.decode("utf-8", "replace")

		paths = re.findall(
			r"\bflash-kernel\s+(?:--[^\s]+\s+)*['\"]?(/boot/[A-Za-z0-9._/+:-]+)",
			postinst_data
		)

		paths = list(dict.fromkeys(paths))

		if len(paths) == 1:
			identified_scripts.append((script_name, paths[0]))

	if len(identified_scripts) != 1:
		raise RuntimeError(
			"The kernel post-install scripts do not identify exactly one kernel image."
		)

	script_name, kernel_boot_path = identified_scripts[0]
	kernel_member = _normaliseTarMember(kernel_boot_path)

	kernel_source = None
	current = kernel_member
	visited = set()

	for unused in range(32):
		if current in visited:
			break

		visited.add(current)

		if current in boot_files:
			kernel_source = boot_files[current]
			break

		link_info = boot_links.get(current)
		if not link_info:
			break

		link_name, is_symlink = link_info

		if is_symlink and not link_name.startswith("/"):
			target = os.path.normpath(
				os.path.join(os.path.dirname(current), link_name)
			).replace("\\", "/")
		else:
			target = link_name.lstrip("/")

		target = _normaliseTarMember(target)

		if not target.startswith("boot/"):
			break

		current = target

	if not kernel_source or not os.path.isfile(kernel_source):
		raise RuntimeError(
			"The kernel image referenced by %s was not found: %s" %
			(script_name, kernel_boot_path)
		)

	kernel_path = os.path.join(workdir, "kernel-from-image.bin")
	temp_path = kernel_path + ".tmp"

	for path in (kernel_path, temp_path):
		if os.path.islink(path) or (
			os.path.lexists(path) and not os.path.isfile(path)
		):
			raise RuntimeError("Invalid extracted kernel path: %s" % path)

		if os.path.exists(path):
			os.unlink(path)

	shutil.copyfile(kernel_source, temp_path)

	if not os.path.isfile(temp_path) or os.path.getsize(temp_path) <= 0:
		raise RuntimeError("The extracted kernel image is empty.")

	os.rename(temp_path, kernel_path)

	_writeLog(
		log,
		"Extracted kernel image: %s (%s bytes)" %
		(kernel_boot_path, os.path.getsize(kernel_path))
	)

	shutil.rmtree(boot_dir)

	return kernel_path

def _imageChoices(device_path, boxtype):
	images = []
	try:
		names = os.listdir(device_path)
	except OSError:
		return images

	model_name = str(boxtype or "").strip().lower()
	if not model_name:
		return images

	for name in names:
		lower = name.lower()
		if not lower.endswith((".xz", ".bz2", ".zip")):
			continue
		if model_name not in lower:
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

	images = _imageChoices(device_path, boxtype)
	if not images:
		message = _("No (xz) or (bz2) or (zip)\nimage was found in the selected path:\n%s") % device_path
		_openMessage(session, message)
		return

	session.openWithCallback(
		lambda selected: _imageSelected(session, device_path, selected),
		ChoiceBox,
		title=_("Select image to flash"),
		list=images
	)


def _imageSelected(session, device_path, selected):
	if not selected or len(selected) < 2:
		return

	image_path = os.path.abspath(selected[1])
	if not os.path.isfile(image_path) or os.path.islink(image_path):
		_openMessage(session, _("The selected image file is no longer available."))
		return

	try:
		try:
			if os.path.exists(LOG_FILE):
				os.remove(LOG_FILE)
		except Exception:
			pass

		boxtype = _getModel()
		logdata("boxtype", boxtype)
		model = boxtype
		logdata("selected_image", image_path)
		lower = image_path.lower()
		job = {
			"model": model,
			"image_path": image_path,
			"device_path": device_path,
			"image_type": "tar_xz" if lower.endswith(".xz") else "tar_bz2",
			"zip_member": None,
			"zip_model": None,
			"zip_kernel_member": None,
			"kernel_path": None,
			"kernel_from_archive": False,
			"workdir": None
		}

		required_space = 1024 * 1024
		if lower.endswith(".zip"):
			member, image_type, member_size, member_model = _zipMemberForModel(image_path, model)
			job["image_type"] = image_type
			job["zip_member"] = member
			job["zip_model"] = member_model
			kernel_member = _zipKernelMember(image_path, member)

			if kernel_member:
				job["zip_kernel_member"], kernel_size = kernel_member
				required_space = member_size + kernel_size + WORKSPACE_RESERVE_BYTES
			else:
				job["kernel_from_archive"] = True
				required_space = member_size + 64 * 1024 * 1024 + WORKSPACE_RESERVE_BYTES

		else:
			job["kernel_path"] = _findKernelFile(os.path.dirname(image_path), model)
			image_size = os.path.getsize(image_path)

			if not job["kernel_path"]:
				job["kernel_from_archive"] = True
				required_space = image_size + 64 * 1024 * 1024 + WORKSPACE_RESERVE_BYTES
			else:
				required_space = image_size + os.path.getsize(job["kernel_path"]) + WORKSPACE_RESERVE_BYTES

		workdir = _createWorkdir(image_path, required_space)

		job["workdir"] = workdir
		_appendDebug("GUI: prepared flash job: %s" % repr(job))
		job_path = os.path.join(workdir, "flash-job.json")
		with open(job_path, "w") as job_file:
			json.dump(job, job_file)

		marker = os.path.join(workdir, "flash-progress.marker")
		with open(marker, "w") as marker_file:
			marker_file.write("BackupFlash internal flash operation\n")

	except Exception as error:
		_appendDebug("GUI: image preparation failed: %s" % traceback.format_exc())
		try:
			if "workdir" in locals() and workdir and os.path.basename(workdir).startswith((".backupflash-flash-", "backupflash-flash-")):
				_removeWorkdir(workdir, image_path)
		except Exception:
			pass
		_openMessage(session, _("Unable to prepare the selected image:\n%s") % str(error), MessageBox.TYPE_ERROR)
		return

	_startFlash(session, job, True)


def _startFlash(session, job, answer):
	if not answer:
		_removeWorkdir(job.get("workdir"), job.get("image_path"))
		return

	logdata("flash_confirmed", "yes")
	_appendDebug("GUI: internal flash operation confirmed; starting read-only preflight")
	_appendDebug("GUI: flash job: %s" % repr(job))

	wait_state = {"ready": False, "retval": None, "dialog": None}

	def waitClosed(*args):
		if not wait_state.get("ready"):
			return
		_showPreflightResult(session, job, wait_state.get("retval"))

	wait_dialog = session.openWithCallback(
		waitClosed,
		MessageBox,
		_("Wait to start flash image"),
		MessageBox.TYPE_INFO,
		timeout=0
	)
	wait_state["dialog"] = wait_dialog
	_launchOfgwriteWorker(session, job, False, wait_state)


def _finishPreflightWait(wait_state, retval):
	if wait_state is None:
		return

	wait_state["retval"] = retval
	wait_state["ready"] = True
	wait_dialog = wait_state.get("dialog")
	wait_state["dialog"] = None

	if wait_dialog is not None:
		try:
			wait_dialog.close()
		except Exception as error:
			_appendDebug("GUI: unable to close preflight wait dialog: %s" % str(error))
	else:
		_appendDebug("GUI: preflight wait dialog was already closed")


def _showPreflightResult(session, job, retval):
	if retval == 0:
		_appendDebug("GUI: ofgwrite read-only preflight passed")
		message = _(
			"The image and flash target checks passed. No data has been written.\n\n"
			"Review the detected kernel and rootfs targets in /tmp/backupflash.log.\n\n"
			"Continue with the actual internal flash?"
		)
		session.openWithCallback(
			lambda answer: _continueOfgwriteFlash(session, job, answer),
			MessageBox,
			message,
			MessageBox.TYPE_YESNO,
			default=False,
			timeout=0
		)
	else:
		_removeWorkdir(job.get("workdir"), job.get("image_path"))
		message = _(
			"The image or flash target validation failed.\n"
			"No flash data was written.\n\n"
			"Please check /tmp/backupflash.log."
		)
		_openMessage(session, message, MessageBox.TYPE_ERROR)


def _launchOfgwriteWorker(session, job, write, preflight_wait=None):
	job["write"] = bool(write)
	job_path = os.path.join(job["workdir"], "flash-job.json")
	try:
		with open(job_path, "w") as job_file:
			json.dump(job, job_file)
	except Exception as error:
		if not write and preflight_wait is not None:
			_finishPreflightWait(preflight_wait, 1)
		else:
			_removeWorkdir(job.get("workdir"), job.get("image_path"))
			_openMessage(session, _("Unable to prepare the flash worker:\n%s") % str(error), MessageBox.TYPE_ERROR)
		return

	result = {"retval": None}

	def finished(retval):
		result["retval"] = retval
		if not write:
			_finishPreflightWait(preflight_wait, retval)
		else:
			closed()

	def closed(*args):
		retval = result.get("retval")
		if retval == 0:
			_appendDebug("GUI: ofgwrite detached successfully; its own progress display and reboot sequence are now in control.")
			_appendDebug("GUI: preserving flash workspace for the detached ofgwrite process: %s" % job.get("workdir"))
		else:
			_appendDebug("GUI: ofgwrite could not be started; preserving workspace for diagnostics: %s" % job.get("workdir"))
			message = _(
				"Unable to start the internal flash operation.\n\n"
				"The temporary image files have been preserved.\n"
				"Please check /tmp/backupflash.log and the ofgwrite.log in the temporary flash directory."
			)
			_openMessage(session, message, MessageBox.TYPE_ERROR)

	python_name = "python3" if sys.version_info[0] >= 3 else "python"
	python_bin = _findBinary(python_name) or sys.executable or "/usr/bin/python"
	command = "%s %s --worker %s" % (
		_quote(python_bin),
		_quote(PLUGIN_FILE),
		_quote(job_path)
	)
	title = _("Flashing internal image") if write else _("Checking internal flash targets")
	_appendDebug("GUI: launching ofgwrite %s worker" % ("flash" if write else "preflight"))
	_appendDebug("GUI: selected Python executable: %s" % python_bin)
	_appendDebug("GUI: worker command: %s" % command)

	runner = FlashWorkerRunner(command, finished)
	_ACTIVE_FLASH_WORKERS.append(runner)
	runner.start()


def _continueOfgwriteFlash(session, job, answer):
	if not answer:
		_appendDebug("GUI: actual flash cancelled after successful preflight")
		_removeWorkdir(job.get("workdir"), job.get("image_path"))
		return
	logdata("flash_write_confirmed", "yes")
	_appendDebug("GUI: actual flash confirmed after successful preflight")
	_appendDebug("GUI: starting actual flash without opening another wait dialog")
	_launchOfgwriteWorker(session, job, True)


def _freeSpace(path):
	info = os.statvfs(path)
	return info.f_bavail * info.f_frsize


def _createWorkdir(image_path, required_space):
	tmp_parent = os.path.realpath("/tmp")
	backup_parent = os.path.realpath(os.path.dirname(os.path.abspath(image_path)) or ".")

	try:
		tmp_free = _freeSpace(tmp_parent)
	except Exception:
		tmp_free = 0

	if tmp_free > MIN_TMP_FREE_BYTES and tmp_free >= required_space:
		work_parent = tmp_parent
		prefix = "backupflash-flash-"
		_appendDebug("GUI: using /tmp workspace; available=%s bytes, required=%s bytes" % (tmp_free, required_space))
	else:
		work_parent = backup_parent
		prefix = ".backupflash-flash-"
		backup_free = _freeSpace(work_parent)
		if backup_free < required_space:
			raise ValueError(_("Not enough free space for the temporary flash files. Required: %s MB.") % int((required_space + 1048575) / 1048576))
		_appendDebug("GUI: using image backup directory workspace; /tmp available=%s bytes, backup available=%s bytes, required=%s bytes" % (tmp_free, backup_free, required_space))

	return tempfile.mkdtemp(prefix=prefix, dir=work_parent)


def _quote(value):
	value = str(value)
	return "'" + value.replace("'", "'\\''") + "'"


def _removeWorkdir(path, image_path=None):
	if not path:
		return

	path = os.path.abspath(path)
	name = os.path.basename(path)
	if not name.startswith((".backupflash-flash-", "backupflash-flash-")):
		return
	if path in ("/", "/tmp") or os.path.islink(path) or not os.path.isdir(path):
		return

	real_path = os.path.realpath(path)
	if real_path != path:
		return

	allowed_parents = [os.path.realpath("/tmp")]
	if image_path:
		allowed_parents.append(os.path.realpath(os.path.dirname(os.path.abspath(image_path)) or "."))
	if os.path.dirname(real_path) not in allowed_parents:
		_appendDebug("GUI: refusing to remove work directory outside approved locations: %s" % real_path)
		return

	prefix = real_path.rstrip("/") + "/"
	for source, mountpoint in _readMounts():
		mountpoint = os.path.realpath(mountpoint)
		if mountpoint == real_path or mountpoint.startswith(prefix):
			_appendDebug("GUI: refusing to remove work directory containing a mount: %s" % real_path)
			return

	try:
		shutil.rmtree(real_path)
		_appendDebug("GUI: removed temporary work directory: %s" % real_path)
	except Exception as error:
		_appendDebug("GUI: unable to remove temporary work directory %s: %s" % (real_path, str(error)))


def _writeLog(log, message):
	try:
		text = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), str(message))
		log.write(text + "\n")
		log.flush()
	except Exception:
		pass


def _appendDebug(message):
	if WORKER_MODE:
		_writeLog(sys.stdout, message)
	else:
		try:
			logdata("flashinternal", message)
		except Exception:
			pass


def _run(command, log, output_path=None):
	command_text = " ".join([str(x) for x in command])
	_writeLog(log, "COMMAND START: %s" % command_text)
	started = time.time()
	output_file = None
	try:
		if output_path:
			output_file = open(output_path, "w")
			_writeLog(log, "COMMAND OUTPUT FILE: %s" % output_path)
			result = subprocess.call(command, stdout=output_file, stderr=subprocess.STDOUT)
		else:
			result = subprocess.call(command, stdout=log, stderr=log)
	except Exception as error:
		_writeLog(log, "COMMAND EXCEPTION after %.2f seconds: %s" % (time.time() - started, str(error)))
		raise
	finally:
		if output_file is not None:
			output_file.flush()
			output_file.close()
	if output_path:
		_writeLog(log, "COMMAND PARENT EXIT: %s (%.2f seconds)" % (result, time.time() - started))
	else:
		_writeLog(log, "COMMAND EXIT: %s (%.2f seconds)" % (result, time.time() - started))
	if result != 0:
		raise RuntimeError("Command failed (%s): %s" % (result, command_text))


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


def _rootDeviceFromCmdline():
	try:
		with open("/proc/cmdline", "r") as command_file:
			fields = command_file.read().split()
	except IOError:
		return None

	root_value = None
	for field in fields:
		if field.startswith("root="):
			root_value = field.split("=", 1)[1]
			break

	if not root_value:
		return None
	if root_value.startswith("/dev/"):
		return root_value

	link_path = None
	if root_value.startswith("UUID="):
		link_path = "/dev/disk/by-uuid/" + root_value[5:]
	elif root_value.startswith("LABEL="):
		link_path = "/dev/disk/by-label/" + root_value[6:]
	elif root_value.startswith("PARTUUID="):
		link_path = "/dev/disk/by-partuuid/" + root_value[9:]

	if link_path and os.path.exists(link_path):
		return os.path.realpath(link_path)
	return None


def _readCmdlineOptions():
	options = {}
	try:
		with open("/proc/cmdline", "r") as command_file:
			fields = command_file.read().split()
	except (IOError, OSError):
		return options

	for field in fields:
		if "=" in field:
			key, value = field.split("=", 1)
			options[key] = value
	return options


def _sameDevice(source, target):
	source = _decodeMountField(source)
	target = _decodeMountField(target)

	# Multiboot loaders may replace /dev/root after mounting the original
	# root filesystem. Resolve the mount-table alias from the kernel boot
	# argument instead of following the rewritten /dev/root symlink.
	if source == "/dev/root":
		boot_root = _rootDeviceFromCmdline()
		if boot_root:
			_appendDebug("Resolving /dev/root mount alias to original boot root: %s" % boot_root)
			source = boot_root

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
	if not match:
		return False

	ubi_name = match.group(1)
	expected_ubi = _ubiDeviceForMtd(layout.get("mtd_rootfs", -1))
	if not expected_ubi or ubi_name != expected_ubi:
		return False

	if not volume_name:
		return True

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
	_appendDebug("Checking backup source location: %s" % image_path)
	matching_mount = None
	for source, mountpoint in _readMounts():
		mountpoint = os.path.realpath(mountpoint)
		if image_path == mountpoint or image_path.startswith(mountpoint.rstrip("/") + "/"):
			if matching_mount is None or len(mountpoint) > len(matching_mount[1]):
				matching_mount = (source, mountpoint)
	if matching_mount:
		_appendDebug("Backup source filesystem: %s mounted at %s" % matching_mount)
		if layout.get("rootfs_target"):
			if _mountMatchesTarget(matching_mount[0], layout.get("rootfs", ""), layout):
				raise RuntimeError("The selected backup file is stored on the internal rootfs being replaced. Move it to another storage device first.")
		else:
			root_source = None
			for source, mountpoint in _readMounts():
				if mountpoint == "/":
					root_source = source
					break
			if root_source and _sameDevice(matching_mount[0], root_source):
				raise RuntimeError("The backup image is stored on the running root filesystem, but the internal flash target could not be identified safely.")
			_appendDebug("Internal rootfs target is not explicitly known; ofgwrite read-only detection will verify it.")


def _checkBlockDeviceAvailable(target, log=None):
	if not target.startswith("/dev/"):
		return

	flags = os.O_RDONLY | getattr(os, "O_EXCL", 0)
	flags |= getattr(os, "O_NONBLOCK", 0)
	try:
		descriptor = os.open(target, flags)
	except OSError as error:
		if error.errno == errno.EBUSY:
			message = "The internal rootfs block device is still in use by the running system: %s" % target
		else:
			message = "Unable to acquire the internal rootfs block device exclusively: %s (%s)" % (target, str(error))
		if log:
			_writeLog(log, message)
		raise RuntimeError(message)
	else:
		os.close(descriptor)
		if log:
			_writeLog(log, "Internal rootfs block device is not held by another user: %s" % target)


def _checkTargetUnused(target, model, layout, allow_unmount=False, log=None):
	_writeLog(log, "Checking target is not mounted or in use: %s" % target) if log else _appendDebug("Checking target is not mounted or in use: %s" % target)
	mounts = _readMounts()
	for source, mountpoint in mounts:
		if log:
			_writeLog(log, "Current mount: %s -> %s" % (source, mountpoint))
		if _mountMatchesTarget(source, target, layout):
			if mountpoint == "/":
				raise RuntimeError("The running system uses the internal root filesystem. Flashing has been refused to protect the running image.")
			if not allow_unmount:
				raise RuntimeError("The internal root filesystem device is mounted at %s." % mountpoint)

	if log:
		_writeLog(log, "Mount aliases checked, including the original boot root when /dev/root has been replaced.")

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

	# The kernel's exclusive-open check also catches hidden or stacked mounts
	# which are not represented reliably by /proc/self/mounts on older kernels.
	_checkBlockDeviceAvailable(target, log)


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


def _readFirstLine(path):
	try:
		with open(path, "r") as source_file:
			return source_file.readline().strip()
	except (IOError, OSError):
		return ""


def _readMachineProperties():
	properties = {}
	property_files = (
		"/etc/image-version",
		"/usr/lib/enigma.info",
		"/usr/lib/enigma.conf",
		"/etc/enigma.info"
	)

	for path in property_files:
		try:
			with open(path, "r") as property_file:
				for line in property_file:
					line = line.strip()
					if not line or line.startswith("#") or "=" not in line:
						continue
					key, value = line.split("=", 1)
					key = key.strip().lower()
					value = value.strip().strip("\\\"").strip("'")
					if key not in properties and value:
						properties[key] = value
		except (IOError, OSError):
			continue

	return properties


def _mtdNumberForUbi(ubi_name):
	match = re.match(r"^ubi([0-9]+)$", str(ubi_name))
	if not match:
		return None

	mtd_path = os.path.join("/sys/class/ubi", ubi_name, "mtd_num")
	try:
		with open(mtd_path, "r") as mtd_file:
			return int(mtd_file.read().strip())
	except Exception:
		return None


def _normaliseOfgwriteTarget(value, role):
	value = str(value or "").strip().strip("\\\"").strip("'")
	if not value:
		return None

	if value.startswith("/dev/"):
		value = os.path.basename(value)

	if re.match(r"^mtdblock[0-9]+$", value):
		value = value.replace("mtdblock", "mtd", 1)

	ubi_match = re.match(r"^(ubi[0-9]+)(?::|_)", value)
	if ubi_match:
		mtd_number = _mtdNumberForUbi(ubi_match.group(1))
		if mtd_number is not None:
			value = "mtd%s" % mtd_number

	if re.match(r"^mtd[0-9]+$", value):
		return value
	if re.match(r"^mmcblk[0-9]+p[0-9]+$", value):
		return value
	if re.match(r"^sd[a-z]+[0-9]+$", value):
		return value
	if re.match(r"^boot[0-9]*$", value):
		return value
	if role == "rootfs" and value == "dreambox-rootfs":
		return value

	return None


def _findMtdTarget(role):
	mtd_info = _getMtdInfo()
	if role == "kernel":
		preferred = ("kernel", "nkernel", "boot")
	else:
		preferred = ("rootfs", "dreambox-rootfs", "root")

	for expected_name in preferred:
		matches = [
			name for name, info in mtd_info.items()
			if info["name"].lower() == expected_name or info["name"].lower().endswith("." + expected_name)
		]
		if len(matches) == 1:
			return matches[0]
		if len(matches) > 1:
			return None
	return None


def _findBlockTarget(role, model=None):
	base = "/sys/class/block"
	if not os.path.isdir(base):
		return None

	if role == "kernel":
		preferred = ("kernel", "boot", "linuxkernel1", "linuxkernel")
	else:
		preferred = ("rootfs", "dreambox-rootfs", "root")

	internal_disk = _internalDiskName(model)
	partitions = {}
	try:
		names = os.listdir(base)
	except OSError:
		return None

	for name in names:
		partition_path = os.path.join(base, name)
		if not os.path.exists(os.path.join(partition_path, "partition")):
			continue
		if internal_disk and _physicalDiskName(name) != internal_disk:
			continue
		uevent_path = os.path.join(partition_path, "uevent")
		try:
			with open(uevent_path, "r") as uevent_file:
				for line in uevent_file:
					if line.startswith("PARTNAME="):
						part_name = line.split("=", 1)[1].strip().strip('"').lower()
						partitions.setdefault(part_name, []).append(name)
						break
		except (IOError, OSError):
			continue

	for expected_name in preferred:
		matches = partitions.get(expected_name, [])
		if len(matches) == 1:
			return matches[0]
		if len(matches) > 1:
			return None

	if internal_disk:
		return _findGptPartition(internal_disk, preferred)
	return None


def _getMachineTargetValue(role, properties, log, model=None):
	if role == "kernel":
		proc_path = "/proc/getMachineMtdKernel"
		property_key = "mtdkernel"
	else:
		proc_path = "/proc/getMachineMtdRoot"
		property_key = "mtdrootfs"

	value = _normaliseOfgwriteTarget(_readFirstLine(proc_path), role)
	if value:
		_writeLog(log, "Detected %s target from %s: %s" % (role, proc_path, value))
		return value, "proc"

	value = _normaliseOfgwriteTarget(properties.get(property_key), role)
	if value:
		_writeLog(log, "Detected %s target from image metadata (%s): %s" % (role, property_key, value))
		return value, "metadata"

	value = _findMtdTarget(role)
	if value:
		_writeLog(log, "Detected %s target from /proc/mtd partition name: %s" % (role, value))
		return value, "mtd-label"

	value = _findBlockTarget(role, model)
	if value:
		_writeLog(log, "Detected %s target from sysfs PARTNAME: %s" % (role, value))
		return value, "gpt-label"

	_writeLog(log, "No authoritative %s target was found in system metadata or partition labels." % role)
	return None, None


def _mtdNumberFromTarget(target):
	match = re.match(r"^mtd([0-9]+)$", str(target or ""))
	return int(match.group(1)) if match else None


def _validateOfgwriteTarget(target, role, log, target_source=None):
	if not target:
		raise RuntimeError("Unable to identify the internal %s target from system partition metadata." % role)

	mtd_number = _mtdNumberFromTarget(target)
	if mtd_number is not None:
		mtd_name = "mtd%s" % mtd_number
		mtd_info = _getMtdInfo()
		if mtd_name not in mtd_info:
			raise RuntimeError("The %s target is not present in /proc/mtd: %s" % (role, target))
		partition_name = mtd_info[mtd_name]["name"].lower()
		if role == "kernel" and "rootfs" in partition_name:
			raise RuntimeError("The selected MTD target is labelled as rootfs, not kernel: %s (%s)" % (target, partition_name))
		if role == "rootfs" and any(token in partition_name for token in ("kernel", "boot")):
			raise RuntimeError("The selected MTD target is labelled as kernel/boot, not rootfs: %s (%s)" % (target, partition_name))
		device = "/dev/%s" % mtd_name
		if not os.path.exists(device) or not stat.S_ISCHR(os.stat(device).st_mode):
			raise RuntimeError("The %s MTD device is unavailable: %s" % (role, device))
		_writeLog(log, "Verified %s MTD target: %s (%s; source=%s)" % (role, target, partition_name, target_source or "unknown"))
		return

	if target == "dreambox-rootfs":
		block_device = "/dev/%s" % target
		try:
			block_stat = os.stat(block_device)
		except OSError:
			block_stat = None

		if block_stat and stat.S_ISBLK(block_stat.st_mode):
			_writeLog(log, "Verified rootfs block target: %s (rdev=%s; source=%s)" % (
				block_device, block_stat.st_rdev, target_source or "unknown"
			))
			return

		mtd_info = _getMtdInfo()
		matches = [name for name, info in mtd_info.items() if info["name"].lower() == target]
		if len(matches) != 1:
			raise RuntimeError("Unable to uniquely identify the dreambox-rootfs MTD target.")
		device = "/dev/%s" % matches[0]
		if not os.path.exists(device) or not stat.S_ISCHR(os.stat(device).st_mode):
			raise RuntimeError("The rootfs MTD device is unavailable: %s" % device)
		_writeLog(log, "Verified rootfs MTD target: %s" % matches[0])
		return

	device = "/dev/%s" % target
	if not os.path.exists(device):
		raise RuntimeError("The %s block target does not exist: %s" % (role, device))
	device_stat = os.stat(device)
	if not stat.S_ISBLK(device_stat.st_mode):
		raise RuntimeError("The %s target is not a block device: %s" % (role, device))
	_writeLog(log, "Verified %s block target: %s (rdev=%s)" % (role, device, device_stat.st_rdev))


def _blockParentName(target):
	name = os.path.basename(str(target or ""))
	if not name:
		return None

	sysfs_path = os.path.join("/sys/class/block", name)
	if not os.path.exists(sysfs_path):
		return None

	try:
		if os.path.exists(os.path.join(sysfs_path, "partition")):
			return os.path.basename(os.path.dirname(os.path.realpath(sysfs_path)))
	except Exception:
		return None
	return name


def _physicalDiskName(target):
	name = os.path.basename(str(target or ""))
	if not name:
		return None

	match = re.match(r"^(mmcblk[0-9]+)boot[0-9]+$", name)
	if match:
		return match.group(1)

	parent = _blockParentName(name)
	return parent or name


def _internalDiskName(model=None):
	if model in ("dm7080", "dm820", "dm900", "dm920", "dreamone", "dreamtwo"):
		if os.path.exists("/dev/mmcblk0"):
			return "mmcblk0"

	root_device = _rootDeviceFromCmdline()
	if root_device:
		root_device = os.path.realpath(root_device)
		name = os.path.basename(root_device)
		parent = _physicalDiskName(name)
		if parent and parent.startswith(("mmcblk", "sd", "nvme")):
			return parent
	return None


def _partitionDeviceName(disk_name, partition_number):
	base = "/sys/class/block"
	if os.path.isdir(base):
		for name in os.listdir(base):
			partition_path = os.path.join(base, name)
			if not os.path.exists(os.path.join(partition_path, "partition")):
				continue
			try:
				current_number = int(_readFirstLine(os.path.join(partition_path, "partition")))
			except (TypeError, ValueError):
				continue
			if current_number == partition_number and _physicalDiskName(name) == disk_name:
				return name

	if disk_name.startswith(("mmcblk", "nvme")):
		return "%sp%s" % (disk_name, partition_number)
	return "%s%s" % (disk_name, partition_number)


def _gptPartitionEntries(disk_name, log=None):
	if not disk_name:
		return []

	disk_path = "/dev/%s" % disk_name
	sector_size = 512
	sector_size_path = os.path.join("/sys/class/block", disk_name, "queue", "logical_block_size")
	try:
		value = _readFirstLine(sector_size_path)
		if value:
			sector_size = int(value)
	except (TypeError, ValueError):
		pass

	if sector_size < 512 or sector_size > 65536 or sector_size & (sector_size - 1):
		raise RuntimeError("Invalid logical sector size for GPT disk %s: %s" % (disk_path, sector_size))

	try:
		with open(disk_path, "rb") as disk_file:
			disk_file.seek(sector_size)
			header = disk_file.read(sector_size)
			if len(header) < 92 or header[:8] != b"EFI PART":
				return []
			header_size = struct.unpack_from("<I", header, 12)[0]
			if header_size < 92 or header_size > sector_size:
				raise RuntimeError("Invalid GPT header size on %s." % disk_path)
			entry_lba, entry_count, entry_size = struct.unpack_from("<QII", header, 72)
			if entry_lba <= 1 or entry_count <= 0 or entry_count > 4096 or entry_size < 128 or entry_size > 4096:
				raise RuntimeError("Invalid GPT partition entry geometry on %s." % disk_path)
			disk_file.seek(entry_lba * sector_size)
			entries_data = disk_file.read(entry_count * entry_size)
	except (IOError, OSError) as error:
		if log:
			_writeLog(log, "Unable to read GPT partition entries from %s: %s" % (disk_path, str(error)))
		return []

	if len(entries_data) < entry_count * entry_size:
		if log:
			_writeLog(log, "GPT partition entry table is truncated on %s." % disk_path)
		return []

	partitions = []
	for index in range(entry_count):
		start = index * entry_size
		entry = entries_data[start:start + entry_size]
		if entry[:16] == b"\x00" * 16:
			continue
		try:
			first_lba, last_lba = struct.unpack_from("<QQ", entry, 32)
			part_name = entry[56:128].decode("utf-16le", "ignore").split("\x00", 1)[0].strip()
		except Exception:
			continue
		if not part_name or last_lba < first_lba:
			continue
		partition_number = index + 1
		device_name = _partitionDeviceName(disk_name, partition_number)
		partitions.append({
			"number": partition_number,
			"name": part_name,
			"device": device_name,
			"first_lba": first_lba,
			"last_lba": last_lba
		})

	if log:
		_writeLog(log, "GPT partition labels on %s: %s" % (disk_path, repr([(item["number"], item["name"], item["device"]) for item in partitions])))
	return partitions


def _findGptPartition(disk_name, names, log=None):
	wanted = set(value.lower() for value in names)
	matches = []
	for item in _gptPartitionEntries(disk_name, log):
		if item["name"].lower() in wanted:
			device_path = "/dev/%s" % item["device"]
			if os.path.exists(device_path):
				matches.append(item["device"])
	if len(matches) == 1:
		return matches[0]
	if len(matches) > 1 and log:
		_writeLog(log, "GPT partition label is ambiguous (%s): %s" % (", ".join(sorted(wanted)), repr(matches)))
	return None


def _hasGpt(target, log):
	if _mtdNumberFromTarget(target) is not None:
		_writeLog(log, "GPT check not applicable to MTD rootfs target: %s" % target)
		return False

	if target == "dreambox-rootfs":
		device = "/dev/%s" % target
		try:
			is_block = stat.S_ISBLK(os.stat(device).st_mode)
		except OSError:
			is_block = False

		if not is_block:
			_writeLog(log, "GPT check not applicable to MTD rootfs target: %s" % target)
			return False

	parent = _blockParentName(target)
	if not parent:
		raise RuntimeError("Unable to identify the parent disk for GPT verification: %s" % target)

	disk_path = "/dev/%s" % parent
	try:
		with open(disk_path, "rb") as disk_file:
			disk_file.seek(512)
			signature = disk_file.read(8)
	except (IOError, OSError) as error:
		raise RuntimeError("Unable to read the partition table from %s: %s" % (disk_path, str(error)))

	result = signature == b"EFI PART"
	_writeLog(log, "Partition table for %s: %s" % (disk_path, "GPT" if result else "not GPT"))
	return result


def _getFlashLayout(model, log):
	properties = _readMachineProperties()
	kernel_target, kernel_source = _getMachineTargetValue("kernel", properties, log, model)
	rootfs_target, rootfs_source = _getMachineTargetValue("rootfs", properties, log, model)

	mtd_rootfs = _mtdNumberFromTarget(rootfs_target)
	if mtd_rootfs is None and rootfs_target == "dreambox-rootfs":
		mtd_target = _findMtdTarget("rootfs")
		mtd_rootfs = _mtdNumberFromTarget(mtd_target)

	layout = {
		"kind": "unknown",
		"rootfs": "",
		"rootfs_target": rootfs_target,
		"rootfs_source": rootfs_source,
		"kernel_target": kernel_target,
		"kernel_source": kernel_source,
		"mtd_rootfs": mtd_rootfs,
		"ubi_volume": ""
	}

	if rootfs_target and rootfs_target.startswith(("mmcblk", "sd", "boot")):
		layout["kind"] = "ext4"
		layout["rootfs"] = "/dev/%s" % rootfs_target
	elif rootfs_target == "dreambox-rootfs" and os.path.exists("/dev/dreambox-rootfs") and stat.S_ISBLK(os.stat("/dev/dreambox-rootfs").st_mode):
		layout["kind"] = "ext4"
		layout["rootfs"] = "/dev/dreambox-rootfs"
	elif mtd_rootfs is not None:
		layout["rootfs"] = "/dev/mtdblock%s" % mtd_rootfs
		layout["kind"] = "mtd"
		ubi_name = _ubiDeviceForMtd(mtd_rootfs)
		if ubi_name:
			layout["kind"] = "ubi"
			for source, mountpoint in _readMounts():
				if mountpoint == "/" and source.startswith(ubi_name + ":"):
					layout["ubi_volume"] = source.split(":", 1)[1]
					break

	_writeLog(log, "Resolved machine flash targets: %s" % repr(layout))
	return layout


def _startupSlotNumber(filename):
	name = os.path.basename(filename)
	match = re.match(r"^STARTUP_(?:LINUX_)?([0-9]+)(?:_BOXMODE_[0-9]+)?$", name)
	return int(match.group(1)) if match else None


def _readStartupEntries(directory, log):
	entries = {}
	try:
		filenames = sorted(os.listdir(directory))
	except (IOError, OSError):
		return entries

	for filename in filenames:
		if "DISABLE" in filename:
			continue
		slot_number = _startupSlotNumber(filename)
		if slot_number is None:
			continue
		path = os.path.join(directory, filename)
		if not os.path.isfile(path) or os.path.islink(path):
			continue
		try:
			with open(path, "r") as startup_file:
				content = startup_file.read(8192)
		except (IOError, OSError):
			continue

		options = {}
		for token in content.replace("\n", " ").split():
			token = token.strip().strip('"').strip("'")
			if "=" in token:
				key, value = token.split("=", 1)
				key = key.strip().strip('"').strip("'")
				options[key] = value.strip().strip('"').strip("'")
		root_value = options.get("root") or options.get("rootfs")
		if not root_value:
			continue

		entry = {
			"slot": slot_number,
			"filename": filename,
			"root": root_value,
			"kernel": options.get("kernel"),
			"rootsubdir": options.get("rootsubdir", "").strip("/"),
			"kernelpolicy": options.get("kernelpolicy", ""),
			"ubi": "ubi.mtd" in options,
			"cmdline": content.strip(),
			"cmdlines": [content.strip()]
		}
		previous = entries.get(slot_number)
		if previous:
			for key in ("root", "kernel", "rootsubdir", "kernelpolicy"):
				old_value = previous.get(key) or ""
				new_value = entry.get(key) or ""
				if old_value and new_value and old_value != new_value:
					_writeLog(log, "STARTUP slot %s has different %s values in %s and %s; retaining the first entry as the primary slot definition." % (slot_number, key, previous.get("filename"), filename))
				if not old_value and new_value:
					previous[key] = new_value
			if entry.get("ubi"):
				previous["ubi"] = True
			previous["filename"] += "," + filename
			previous["cmdline"] += " | " + entry["cmdline"]
			previous.setdefault("cmdlines", []).append(content.strip())
		else:
			entries[slot_number] = entry

	if entries:
		_writeLog(log, "Detected STARTUP slot entries in %s: %s" % (directory, repr(entries)))
	return entries


def _startupCandidateDirectories(log):
	directories = []
	for source, mountpoint in _readMounts():
		if mountpoint in ("/boot", "/media/boot", "/mnt/boot", "/data"):
			directories.append(mountpoint)
	return directories


def _readActiveStartupCommand(directory, log):
	for filename in ("cmdline.txt", "STARTUP"):
		path = os.path.join(directory, filename)
		if not os.path.isfile(path) or os.path.islink(path):
			continue
		try:
			with open(path, "r") as startup_file:
				content = startup_file.read(8192)
		except (IOError, OSError):
			continue
		command = " ".join(line.strip() for line in content.splitlines() if line.strip())
		if command:
			_writeLog(log, "Active MultiBoot command found in %s: %s" % (path, command))
			return command
	return None


def _normaliseStartupCommand(command):
	return " ".join(str(command or "").split())


def _hasChkrootMetadataMarker(model, log):
	if model in ("dreamone", "dreamtwo"):
		return False

	startup_device = "/dev/block/by-name/startup"
	if os.path.exists(startup_device):
		_writeLog(log, "Chkroot MultiBoot marker found: %s" % startup_device)
		return True

	others_device = "/dev/block/by-name/others"
	if os.path.exists(others_device):
		try:
			with open(others_device, "rb") as others_file:
				boot_sector = others_file.read(512)
			if len(boot_sector) >= 90:
				filesystem_type = boot_sector[82:90].decode("ascii", "ignore").strip()
				if filesystem_type == "FAT32" or struct.unpack("<I", boot_sector[36:40])[0] != 0:
					_writeLog(log, "Chkroot MultiBoot marker found: %s contains a FAT32 boot sector." % others_device)
					return True
		except (IOError, OSError, struct.error):
			pass
	return False


def _startupEntriesBelongToInternal(entries, model, layout, log):
	if not entries:
		return False

	slot = entries.get(1)
	if slot is None:
		slot = entries[sorted(entries.keys())[0]]
	root_target = _resolveStartupTarget(slot.get("root"), "rootfs")
	if not root_target:
		_writeLog(log, "Ignoring STARTUP metadata because its root target cannot be resolved: %s" % slot.get("root"))
		return False

	mtd_number = _mtdNumberFromTarget(root_target)
	if mtd_number is not None:
		if layout.get("kind") in ("mtd", "ubi") or root_target == layout.get("rootfs_target"):
			return True
		_writeLog(log, "Ignoring STARTUP metadata with MTD root %s; it does not match the detected internal flash layout." % root_target)
		return False

	internal_disk = _internalDiskName(model)
	root_disk = _physicalDiskName(root_target)
	if internal_disk and root_disk:
		if root_disk != internal_disk:
			_writeLog(log, "Ignoring STARTUP metadata: slot root %s is on %s, not internal disk %s." % (root_target, root_disk, internal_disk))
			return False
		return True

	if layout.get("rootfs_target") and root_target == layout.get("rootfs_target"):
		return True

	_writeLog(log, "Ignoring STARTUP metadata because the root device could not be confirmed as internal: %s" % root_target)
	return False


def _readMountedStartupEntries(model, layout, log):
	for directory in _startupCandidateDirectories(log):
		active_command = _readActiveStartupCommand(directory, log)
		if not active_command:
			continue
		entries = _readStartupEntries(directory, log)
		if entries and _startupEntriesBelongToInternal(entries, model, layout, log):
			return entries, directory, active_command

	mount = _findBinary("mount")
	umount = _findBinary("umount")
	if not mount or not umount:
		_writeLog(log, "Cannot scan unmounted MultiBoot boot devices: mount/umount is unavailable.")
		return {}, None, None

	seen = set()
	for device in MULTIBOOT_BOOT_DEVICES:
		if not os.path.exists(device):
			continue
		resolved = os.path.realpath(device)
		if resolved in seen:
			continue
		seen.add(resolved)
		device_name = os.path.basename(resolved)

		already_mounted = False
		for source, mountpoint in _readMounts():
			if _sameDevice(source, resolved):
				already_mounted = True
				active_command = _readActiveStartupCommand(mountpoint, log)
				entries = _readStartupEntries(mountpoint, log) if active_command else {}
				if entries and _startupEntriesBelongToInternal(entries, model, layout, log):
					return entries, mountpoint, active_command
		if already_mounted:
			continue

		temp_dir = tempfile.mkdtemp(prefix="backupflash-multiboot-")
		mounted = False
		entries = {}
		active_command = None
		try:
			_writeLog(log, "Checking MultiBoot metadata on %s (read-only mount)." % resolved)
			result = subprocess.call([mount, "-o", "ro", resolved, temp_dir], stdout=log, stderr=log)
			if result == 0:
				mounted = True
				active_command = _readActiveStartupCommand(temp_dir, log)
				if active_command:
					entries = _readStartupEntries(temp_dir, log)
		finally:
			if mounted:
				unmount_result = subprocess.call([umount, temp_dir], stdout=log, stderr=log)
				if unmount_result != 0:
					raise RuntimeError("Unable to unmount read-only MultiBoot metadata from %s." % resolved)
			try:
				os.rmdir(temp_dir)
			except OSError:
				pass

		if entries and _startupEntriesBelongToInternal(entries, model, layout, log):
			return entries, "mounted:%s" % resolved, active_command

	return {}, None, None

def _resolveStartupTarget(value, role):
	value = str(value or "").strip().strip('"').strip("'")
	if not value:
		return None
	if value.startswith("UUID="):
		uuid = value[5:]
		link = "/dev/disk/by-uuid/" + uuid
		if os.path.exists(link):
			value = os.path.realpath(link)
		else:
			uuid_dir = "/dev/uuid"
			try:
				for name in os.listdir(uuid_dir):
					if _readFirstLine(os.path.join(uuid_dir, name)) == uuid:
						value = "/dev/" + name
						break
			except (IOError, OSError):
				pass
	elif value.startswith("PARTUUID="):
		link = "/dev/disk/by-partuuid/" + value[9:]
		if os.path.exists(link):
			value = os.path.realpath(link)
	elif value.startswith("LABEL="):
		link = "/dev/disk/by-label/" + value[6:]
		if os.path.exists(link):
			value = os.path.realpath(link)
	elif value.startswith("PARTLABEL="):
		link = "/dev/disk/by-partlabel/" + value[10:]
		if os.path.exists(link):
			value = os.path.realpath(link)
	elif value.startswith("/dev/") and os.path.exists(value):
		value = os.path.realpath(value)
	return _normaliseOfgwriteTarget(value, role)


def _deriveStartupKernelTarget(root_value):
	root_target = _resolveStartupTarget(root_value, "rootfs")
	if not root_target:
		return None
	match = re.match(r"^(mmcblk[0-9]+)p([0-9]+)$", root_target)
	if not match:
		return None
	partition_number = int(match.group(2))
	if partition_number <= 1:
		return None
	return "%sp%s" % (match.group(1), partition_number - 1)


def _detectDreamGptMultiBoot(model, log):
	if model not in ("dreamone", "dreamtwo"):
		return None

	disk_name = "mmcblk0"
	if not os.path.exists("/dev/%s" % disk_name):
		_writeLog(log, "Dream GPT MultiBoot check: internal eMMC disk is not present.")
		return None
	partitions = _gptPartitionEntries(disk_name, log)
	if not partitions:
		_writeLog(log, "Dream GPT MultiBoot check: no valid GPT partition table was found.")
		return None

	root_slot_one = []
	additional_slots = []
	for item in partitions:
		label = item["name"].strip().lower()
		if label == "dreambox-rootfs":
			root_slot_one.append(item)
		elif re.match(r"^dreambox-rootfs[0-9]+$", label):
			additional_slots.append(item)

	if not root_slot_one and not additional_slots:
		return None
	if not root_slot_one:
		raise RuntimeError("Dream GPT MultiBoot partitions were found, but the main slot 1 partition (PARTNAME=dreambox-rootfs) is missing.")
	if not additional_slots:
		_writeLog(log, "Dream GPT layout has only the unsuffixed rootfs partition; no multi-slot layout was detected.")
		return None
	if len(root_slot_one) != 1:
		raise RuntimeError("Dream GPT MultiBoot has an ambiguous slot 1 partition.")

	rootfs_target = root_slot_one[0]["device"]
	info = {
		"enabled": True,
		"kind": "dream-gpt",
		"slot": 1,
		"rootfs_target": rootfs_target,
		"kernel_target": None,
		"rootsubdir": "",
		"current_slot": None,
		"slot_count": len(additional_slots) + 1,
		"disk": disk_name
	}
	_writeLog(log, "Detected Dream GPT MultiBoot layout: %s" % repr(info))
	return info


def _detectStartupMultiBoot(model, layout, features, log):
	entries, source, active_command = _readMountedStartupEntries(model, layout, log)
	cmdline = _readCmdlineOptions()
	cmdline_text = ""
	try:
		with open("/proc/cmdline", "r") as command_file:
			cmdline_text = command_file.read().strip()
	except (IOError, OSError):
		pass

	current_subdir = cmdline.get("rootsubdir", "").strip("/")
	current_match = re.match(r"^linuxrootfs([0-9]+)$", current_subdir)
	current_root = _resolveStartupTarget(cmdline.get("root"), "rootfs")
	if not current_root:
		current_root = layout.get("rootfs_target")
	chkroot_marker = "others" in cmdline_text.lower() or "other2" in cmdline_text.lower()
	chkroot_device_marker = _hasChkrootMetadataMarker(model, log)

	if not entries:
		if not current_match and not chkroot_marker and not chkroot_device_marker:
			return None
		if not current_root:
			raise RuntimeError("MultiBoot markers were detected, but the internal rootfs partition could not be identified safely.")
		if not _startupEntriesBelongToInternal({1: {"root": current_root}}, model, layout, log):
			raise RuntimeError("MultiBoot markers were detected, but the running root device could not be confirmed as internal flash.")

		if not current_match:
			raise RuntimeError("Chkroot MultiBoot is present, but its STARTUP slot table could not be read; refusing to guess the currently running slot.")
		current_slot = int(current_match.group(1))
		kernel_target = _resolveStartupTarget(cmdline.get("kernel"), "kernel") or layout.get("kernel_target")
		kernelpolicy = cmdline.get("kernelpolicy", "")
		shared_kernel = bool(current_subdir) and kernelpolicy == "slot1" or (
			"dream-kernel-a" in features and model in ("dm7080", "dm820") and
			(not current_subdir or current_root == "mmcblk0p1")
		)
		info = {
			"enabled": True,
			"kind": "chkroot" if chkroot_marker or chkroot_device_marker or model in ("dm900", "dm920") else "startup",
			"slot": 1,
			"rootfs_target": current_root,
			"kernel_target": kernel_target,
			"rootsubdir": "linuxrootfs1",
			"kernelpolicy": kernelpolicy,
			"ubi": "ubi.mtd" in cmdline,
			"shared_kernel": shared_kernel,
			"current_slot": current_slot,
			"slot_count": None,
			"source": "proc-cmdline"
		}
		_writeLog(log, "Detected internal MultiBoot from /proc/cmdline; selected main slot 1: %s" % repr(info))
		return info

	if 1 not in entries:
		raise RuntimeError("An internal MultiBoot slot table was detected, but STARTUP_1 is missing. Refusing to flash an unknown target.")

	slot_one = entries[1]
	rootfs_target = _resolveStartupTarget(slot_one.get("root"), "rootfs")
	kernel_target = _resolveStartupTarget(slot_one.get("kernel"), "kernel")
	if not rootfs_target:
		raise RuntimeError("STARTUP_1 was found, but its root= target could not be resolved safely.")

	rootsubdir = slot_one.get("rootsubdir", "")
	multi_slot = len(entries) > 1 or bool(re.match(r"^linuxrootfs[0-9]+$", rootsubdir)) or bool(current_match) or chkroot_marker or chkroot_device_marker
	if not multi_slot:
		_writeLog(log, "A STARTUP_1 entry exists, but it does not describe a multi-slot root layout.")
		return None

	if not _startupEntriesBelongToInternal(entries, model, layout, log):
		return None

	if not kernel_target:
		kernel_target = layout.get("kernel_target")
	if not kernel_target and not rootsubdir:
		kernel_target = _deriveStartupKernelTarget(slot_one.get("root"))
		if kernel_target:
			_writeLog(log, "Derived slot 1 kernel target from the STARTUP root partition using the standard adjacent-partition layout: %s" % kernel_target)

	kernelpolicy = slot_one.get("kernelpolicy", "") or cmdline.get("kernelpolicy", "")
	shared_kernel = bool(rootsubdir) and kernelpolicy == "slot1"
	if "dream-kernel-a" in features and model in ("dm7080", "dm820"):
		if not rootsubdir or (rootfs_target == "mmcblk0p1" and rootsubdir == "linuxrootfs1"):
			shared_kernel = True

	active_slot = None
	if active_command:
		active_normalised = _normaliseStartupCommand(active_command)
		for slot_number, slot_data in entries.items():
			commands = slot_data.get("cmdlines") or [slot_data.get("cmdline", "")]
			if any(_normaliseStartupCommand(command) == active_normalised for command in commands):
				active_slot = slot_number
				_writeLog(log, "Current MultiBoot slot matched from active STARTUP file: %s" % active_slot)
				break

	current_slot = None
	if current_match:
		current_slot = int(current_match.group(1))
		if active_slot is not None and active_slot != current_slot:
			raise RuntimeError("The active STARTUP file selects slot %s, but /proc/cmdline reports slot %s. Refusing to flash with inconsistent MultiBoot state." % (active_slot, current_slot))
	elif active_slot is not None:
		current_slot = active_slot

	if current_slot is None:
		matches = []
		current_kernel = _resolveStartupTarget(cmdline.get("kernel"), "kernel")
		for slot_number, slot_data in entries.items():
			slot_root = _resolveStartupTarget(slot_data.get("root"), "rootfs")
			slot_subdir = slot_data.get("rootsubdir", "")
			slot_kernel = _resolveStartupTarget(slot_data.get("kernel"), "kernel")
			root_matches = slot_root == current_root
			subdir_matches = slot_subdir == current_subdir
			kernel_matches = not current_kernel or not slot_kernel or slot_kernel == current_kernel
			if root_matches and subdir_matches and kernel_matches:
				matches.append(slot_number)
		if len(matches) == 1:
			current_slot = matches[0]
			_writeLog(log, "Current MultiBoot slot matched from /proc/cmdline root/kernel targets: %s" % current_slot)

	kind = "chkroot" if chkroot_marker or chkroot_device_marker or (model in ("dm900", "dm920") and bool(rootsubdir)) else "startup"
	if current_slot is None and (kind == "chkroot" or rootsubdir):
		raise RuntimeError("Internal MultiBoot slot 1 was detected, but the currently running slot could not be identified from STARTUP or /proc/cmdline. Refusing to guess the -c value.")
	if current_slot is None:
		current_slot = 1
		_writeLog(log, "Current slot is not required by this partition layout; using ofgwrite's default current slot 1.")

	info = {
		"enabled": True,
		"kind": kind,
		"slot": 1,
		"rootfs_target": rootfs_target,
		"kernel_target": kernel_target,
		"rootsubdir": rootsubdir,
		"kernelpolicy": kernelpolicy,
		"ubi": bool(slot_one.get("ubi")),
		"shared_kernel": shared_kernel,
		"current_slot": current_slot,
		"slot_count": len(entries),
		"source": source
	}
	_writeLog(log, "Detected internal MultiBoot slot table; selected main slot 1: %s" % repr(info))
	return info


def _applyMultiBootLayout(layout, multiboot, log):
	if not multiboot:
		return
	rootfs_target = multiboot.get("rootfs_target")
	kernel_target = multiboot.get("kernel_target")
	if rootfs_target:
		layout["rootfs_target"] = rootfs_target
		layout["rootfs_source"] = "multiboot-slot1"
		if rootfs_target.startswith(("mmcblk", "sd", "boot")):
			layout["rootfs"] = "/dev/%s" % rootfs_target
			layout["kind"] = "ext4"
		else:
			mtd_number = _mtdNumberFromTarget(rootfs_target)
			if mtd_number is not None:
				layout["mtd_rootfs"] = mtd_number
				ubi_name = _ubiDeviceForMtd(mtd_number)
				if multiboot.get("ubi") or ubi_name:
					layout["kind"] = "ubi"
					if ubi_name:
						layout["ubi_volume"] = ubi_name
			layout["rootfs"] = "/dev/mtdblock%s" % mtd_number if mtd_number is not None else layout.get("rootfs", "")
	if kernel_target:
		layout["kernel_target"] = kernel_target
		layout["kernel_source"] = "multiboot-slot1"
	_writeLog(log, "Flash layout updated for MultiBoot slot 1: %s" % repr(layout))


def _detectMultiBoot(model, layout, features, log):
	if model in ("dreamone", "dreamtwo"):
		info = _detectDreamGptMultiBoot(model, log)
		if info:
			_applyMultiBootLayout(layout, info, log)
			return info

	info = _detectStartupMultiBoot(model, layout, features, log)
	if info:
		_applyMultiBootLayout(layout, info, log)
		return info

	_writeLog(log, "No active internal MultiBoot slot table was detected; standard internal flash mode will be used.")
	return None


def _ofgwriteFeatures(binary, log):
	_writeLog(log, "Checking ofgwrite feature support.")
	process = subprocess.Popen([binary, "--features"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
	output = process.communicate()[0]
	if not isinstance(output, str):
		output = output.decode("utf-8", "replace")
	_writeLog(log, "ofgwrite --features output: %s" % output.strip())
	if process.returncode != 0:
		raise RuntimeError("Unable to query ofgwrite feature support (exit %s)." % process.returncode)
	return output.split()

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


def _checkRootfsArchiveSize(archive_path, log):
	_writeLog(log, "PHASE: checking rootfs archive size")
	if not os.path.isfile(archive_path):
		raise RuntimeError("The rootfs TAR archive was not found.")

	archive_size = os.path.getsize(archive_path)
	_writeLog(log, "Rootfs TAR archive size: %s bytes" % archive_size)
	_writeLog(log, "Minimum accepted rootfs TAR size: %s bytes" % MIN_ROOTFS_ARCHIVE_BYTES)
	if archive_size < MIN_ROOTFS_ARCHIVE_BYTES:
		raise RuntimeError("The rootfs TAR archive is smaller than 65 MB and is not accepted.")

	_writeLog(log, "Rootfs TAR archive size accepted.")
	return archive_size


def _checkZipModel(model, zip_model, log):
	if not zip_model:
		_writeLog(log, "ZIP image directory does not specify a receiver model.")
		return

	expected = MODEL_ALIASES.get(model, (model,))
	if zip_model in expected:
		_writeLog(log, "ZIP image directory model matches receiver: %s" % zip_model)
		return

	for other_model, aliases in MODEL_ALIASES.items():
		if zip_model in aliases and other_model != model:
			raise RuntimeError("The ZIP image directory identifies %s, but this receiver is %s." % (zip_model, model))

	if zip_model.startswith("dm") and re.match(r"^dm[0-9]+[a-z0-9]*$", zip_model):
		raise RuntimeError("The ZIP image directory identifies %s, but this receiver is %s." % (zip_model, model))
	if zip_model in ("one", "dreamone", "two", "dreamtwo"):
		zip_model_name = "dreamone" if zip_model in ("one", "dreamone") else "dreamtwo"
		if zip_model_name != model:
			raise RuntimeError("The ZIP image directory identifies %s, but this receiver is %s." % (zip_model, model))

	_writeLog(log, "ZIP image directory model is not a known alias: %s; continuing with the selected receiver model." % zip_model)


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
	_writeLog(log, "PHASE: extracting root filesystem")
	_writeLog(log, "Extraction source: %s" % archive_path)
	_writeLog(log, "Extraction target: %s" % target_root)
	decoder_name = "xz" if compression == "tar_xz" else "bzip2"
	decoder = _findBinary(decoder_name)
	tar = _findBinary("tar")
	decoder_process = subprocess.Popen([decoder, "-dc", archive_path], stdout=subprocess.PIPE, stderr=log)
	extractor = subprocess.Popen([tar, "-xpf", "-", "-C", target_root], stdin=decoder_process.stdout, stdout=log, stderr=log)
	decoder_process.stdout.close()
	extract_result = extractor.wait()
	decode_result = decoder_process.wait()
	_writeLog(log, "Rootfs extraction results: tar=%s decoder=%s" % (extract_result, decode_result))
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
	_writeLog(log, "PHASE: installing internal kernel")
	_writeLog(log, "Kernel install target root: %s" % target_root)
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

	_writeLog(log, "Kernel post-install script: %s" % postinst_path)
	_writeLog(log, "Kernel installer utility: %s" % os.path.join(target_root, flash_kernel))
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
	_writeLog(log, "PHASE: extracting rootfs payload from ZIP")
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
	_writeLog(log, "ZIP payload extracted: %s (%s bytes)" % (payload, os.path.getsize(payload)))
	return payload


def _preflightFlashTools(image_type, layout, log):
	decoder_name = "xz" if image_type == "tar_xz" else "bzip2"
	required = [decoder_name, "tar", "mount", "umount", "chroot", "sync"]
	if layout.get("kind") == "ext4":
		required.append("mkfs.ext4")
	elif not _ubiDeviceForMtd(layout.get("mtd_rootfs", -1)):
		required.append("ubiattach")

	missing = [name for name in required if not _findBinary(name)]
	if missing:
		raise RuntimeError("Required flash utilities are missing: %s" % ", ".join(missing))

	if layout.get("kind") == "ext4":
		device = layout.get("rootfs", "")
		if not device or not os.path.exists(device):
			raise RuntimeError("The internal rootfs partition was not found: %s" % device)
		device_stat = os.stat(device)
		if not stat.S_ISBLK(device_stat.st_mode):
			raise RuntimeError("The internal rootfs target is not a block device: %s" % device)
		_writeLog(log, "Preflight confirmed internal rootfs block device: %s (rdev=%s)" % (device, device_stat.st_rdev))
	else:
		if not os.path.exists("/dev/ubi_ctrl") and not _ubiDeviceForMtd(layout.get("mtd_rootfs", -1)):
			raise RuntimeError("The UBI control device is not available: /dev/ubi_ctrl")

	_writeLog(log, "Flash utility preflight completed successfully.")


def _mountExtRootfs(device, target_root, log):
	_writeLog(log, "PHASE: preparing internal rootfs")
	_writeLog(log, "Internal ext4 rootfs target: %s" % device)
	mkfs = _findBinary("mkfs.ext4")
	mount = _findBinary("mount")
	if not mkfs or not mount:
		raise RuntimeError("mkfs.ext4 or mount is not available on this image.")
	if not os.path.exists(device):
		raise RuntimeError("The internal rootfs partition was not found: %s" % device)
	device_stat = os.stat(device)
	_writeLog(log, "Rootfs device stat: mode=%s rdev=%s size=%s" % (oct(device_stat.st_mode), device_stat.st_rdev, device_stat.st_size))
	if not stat.S_ISBLK(device_stat.st_mode):
		raise RuntimeError("The internal rootfs target is not a block device: %s" % device)

	_checkTargetUnused(device, "", {"kind": "ext4"}, allow_unmount=True, log=log)
	_writeLog(log, "Formatting internal rootfs partition: %s" % device)
	_run([mkfs, "-F", "-m", "0", device], log)
	_run([mount, "-t", "ext4", "-o", "rw,noatime", device, target_root], log)


def _mountUbiRootfs(layout, target_root, log):
	_writeLog(log, "PHASE: preparing internal rootfs")
	mtd_number = layout["mtd_rootfs"]
	mtd_info = _getMtdInfo()
	_writeLog(log, "MTD table: %s" % repr(mtd_info))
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
	_writeLog(log, "Attached UBI device: %s" % ubi_name)
	volume = _ubiVolume(ubi_name, layout["ubi_volume"])
	_writeLog(log, "Located UBI rootfs volume: %s" % (volume or "<missing>"))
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


def _ofgwriteBinary(boxtype):
	if boxtype in ("dreamone", "dreamtwo"):
		name = "ofgwrite-aarch64"
	elif boxtype in ("dm900", "dm920"):
		name = "ofgwrite-armhf"
	else:
		name = "ofgwrite-mipsel"

	path = os.path.join(OFGWRITE_BIN_DIR, name)
	if not os.path.isfile(path) or not os.access(path, os.R_OK):
		raise RuntimeError("The required ofgwrite executable is missing or unreadable: %s" % path)
	return path


def _zipPayloadMatches(path, info):
	if os.path.islink(path) or not os.path.isfile(path):
		return False
	if os.path.getsize(path) != info.file_size:
		return False

	crc = 0
	with open(path, "rb") as staged_file:
		while True:
			chunk = staged_file.read(1024 * 1024)
			if not chunk:
				break
			crc = zlib.crc32(chunk, crc)
	return (crc & 0xffffffff) == info.CRC


def _copyZipMember(image_path, member, destination, log):
	archive = zipfile.ZipFile(image_path, "r")
	source_file = None
	try:
		info = archive.getinfo(member)
		if info.file_size <= 0:
			raise RuntimeError("The ZIP payload is empty: %s" % member)

		if os.path.lexists(destination):
			if os.path.islink(destination) or not os.path.isfile(destination):
				raise RuntimeError("Invalid staged ZIP payload: %s" % destination)
			if _zipPayloadMatches(destination, info):
				_writeLog(log, "Reusing staged ZIP payload: %s (%s bytes)" % (destination, info.file_size))
				return

		source_file = archive.open(member, "r")
		with open(destination, "wb") as target_file:
			shutil.copyfileobj(source_file, target_file, 1024 * 1024)
	finally:
		if source_file is not None:
			source_file.close()
		archive.close()

	if not os.path.isfile(destination) or os.path.getsize(destination) != info.file_size:
		raise RuntimeError("Unable to extract complete ZIP payload: %s" % member)
	if not _zipPayloadMatches(destination, info):
		raise RuntimeError("The extracted ZIP payload failed its CRC check: %s" % member)
	_writeLog(log, "Staged ZIP payload: %s -> %s (%s bytes)" % (member, destination, os.path.getsize(destination)))


def _prepareOfgwriteImage(job, log):
	model = job.get("model")
	image_path = os.path.abspath(job.get("image_path", ""))
	workdir = os.path.abspath(job.get("workdir", ""))
	image_type = job.get("image_type")

	stage_dir = os.path.join(workdir, "ofgwrite-image")
	if os.path.lexists(stage_dir):
		if os.path.islink(stage_dir) or not os.path.isdir(stage_dir):
			raise RuntimeError("Invalid ofgwrite staging directory.")
	else:
		os.mkdir(stage_dir)

	if image_type not in ("tar_xz", "tar_bz2"):
		raise RuntimeError("Unsupported rootfs archive type: %s" % image_type)

	if image_path.lower().endswith(".zip"):
		rootfs_member = job.get("zip_member")
		kernel_member = job.get("zip_kernel_member")

		if not rootfs_member:
			raise RuntimeError("The ZIP backup does not contain a rootfs archive.")

		rootfs_name = rootfs_member.replace("\\", "/").rsplit("/", 1)[-1].lower()
		if rootfs_name not in ("rootfs.tar.xz", "rootfs.tar.bz2", "rootfs-one.tar.bz2", "rootfs-two.tar.bz2"):
			raise RuntimeError("Unsupported rootfs filename in ZIP backup: %s" % rootfs_name)

		rootfs_path = os.path.join(stage_dir, rootfs_name)
		_copyZipMember(image_path, rootfs_member, rootfs_path, log)

		if kernel_member:
			_copyZipMember(image_path, kernel_member, os.path.join(stage_dir, "kernel.bin"), log)
			_writeLog(log, "Using kernel payload included in ZIP: %s" % kernel_member)
		else:
			if not job.get("kernel_from_archive"):
				raise RuntimeError("The ZIP image has no kernel payload and archive extraction was not requested.")

			kernel_path = os.path.join(workdir, "kernel-from-image.bin")
			if not os.path.isfile(kernel_path) or os.path.islink(kernel_path) or os.path.getsize(kernel_path) <= 0:
				kernel_path = _extractKernelFromTarball(rootfs_path, image_type, workdir, log)
			else:
				_writeLog(log, "Reusing kernel extracted during preflight: %s" % kernel_path)

			shutil.copy2(kernel_path, os.path.join(stage_dir, "kernel.bin"))
			_writeLog(log, "Kernel payload staged: %s" % kernel_path)

	else:
		extension = ".xz" if image_type == "tar_xz" else ".bz2"
		rootfs_name = "rootfs.tar" + extension
		rootfs_path = os.path.join(stage_dir, rootfs_name)
		shutil.copy2(image_path, rootfs_path)

		kernel_path = job.get("kernel_path")

		if not kernel_path:
			if not job.get("kernel_from_archive"):
				raise RuntimeError("No kernel payload was found beside the selected rootfs archive.")

			cached_kernel = os.path.join(workdir, "kernel-from-image.bin")
			if os.path.isfile(cached_kernel) and not os.path.islink(cached_kernel) and os.path.getsize(cached_kernel) > 0:
				kernel_path = cached_kernel
				_writeLog(log, "Reusing kernel extracted during preflight: %s" % kernel_path)
			else:
				kernel_path = _extractKernelFromTarball(rootfs_path, image_type, workdir, log)

		if not os.path.isfile(kernel_path) or os.path.islink(kernel_path) or os.path.getsize(kernel_path) <= 0:
			raise RuntimeError("The selected kernel payload is missing or empty.")

		shutil.copy2(kernel_path, os.path.join(stage_dir, "kernel.bin"))
		_writeLog(log, "Staged rootfs archive: %s" % rootfs_name)
		_writeLog(log, "Staged kernel payload: %s" % kernel_path)

	rootfs_path = None
	for name in os.listdir(stage_dir):
		lower = name.lower()
		if lower in ("rootfs.tar.xz", "rootfs.tar.bz2", "rootfs-one.tar.bz2", "rootfs-two.tar.bz2"):
			rootfs_path = os.path.join(stage_dir, name)
			break
	kernel_path = os.path.join(stage_dir, "kernel.bin")

	if not rootfs_path or not os.path.isfile(rootfs_path) or os.path.getsize(rootfs_path) <= 0:
		raise RuntimeError("The staged rootfs archive is missing or empty.")
	if not os.path.isfile(kernel_path) or os.path.getsize(kernel_path) <= 0:
		raise RuntimeError("The staged kernel.bin file is missing or empty.")

	expected_payloads = set((os.path.basename(rootfs_path), "kernel.bin"))
	actual_payloads = set(os.listdir(stage_dir))
	if actual_payloads != expected_payloads:
		raise RuntimeError("The staged image directory must contain only the selected rootfs archive and kernel.bin.")
	_writeLog(log, "Verified payload-only image directory: %s" % ", ".join(sorted(actual_payloads)))

	if model in ("dm820", "dm7080") and os.path.basename(kernel_path) != "kernel.bin":
		raise RuntimeError("DM820/DM7080 require a raw kernel.bin payload.")

	_writeLog(log, "ofgwrite image directory: %s" % stage_dir)
	_writeLog(log, "ofgwrite rootfs payload: %s (%s bytes)" % (rootfs_path, os.path.getsize(rootfs_path)))
	_writeLog(log, "ofgwrite kernel payload: %s (%s bytes)" % (kernel_path, os.path.getsize(kernel_path)))
	return stage_dir


def _clearOfgwriteNewroot(log):
	newroot = "/newroot"

	for pid in os.listdir("/proc"):
		if not pid.isdigit() or pid == str(os.getpid()):
			continue
		try:
			with open("/proc/%s/cmdline" % pid, "rb") as cmdline_file:
				cmdline = cmdline_file.read()
		except (IOError, OSError):
			continue
		if b"ofgwrite_bin" in cmdline:
			raise RuntimeError("A previous ofgwrite process is still running; refusing to clean /newroot.")

	try:
		with open("/proc/mounts", "r") as mounts_file:
			for line in mounts_file:
				fields = line.split()
				if len(fields) < 2:
					continue
				mountpoint = _decodeMountField(fields[1])
				if mountpoint.startswith(newroot + "/"):
					raise RuntimeError("Cannot clean /newroot while a nested mount is active: %s" % mountpoint)
	except IOError as error:
		raise RuntimeError("Unable to inspect mount table before cleaning /newroot: %s" % str(error))

	entries = os.listdir(newroot)
	for name in entries:
		path = os.path.join(newroot, name)
		if os.path.islink(path) or not os.path.isdir(path):
			os.unlink(path)
		else:
			shutil.rmtree(path)

	_writeLog(log, "Reset /newroot; removed stale entries: %s" % (", ".join(entries) if entries else "none"))


def _ensureOfgwriteNewroot(log):
	newroot = "/newroot"
	if os.path.islink(newroot):
		raise RuntimeError("/newroot must not be a symbolic link.")

	mounted_type = None
	try:
		with open("/proc/mounts", "r") as mounts_file:
			for line in mounts_file:
				fields = line.split()
				if len(fields) >= 3 and _decodeMountField(fields[1]) == newroot:
					mounted_type = fields[2]
					break
	except IOError:
		pass

	if mounted_type and mounted_type != "tmpfs":
		raise RuntimeError("/newroot is already mounted with an unexpected filesystem: %s" % mounted_type)

	if mounted_type != "tmpfs":
		if not os.path.isdir(newroot):
			os.makedirs(newroot)
		mount = _findBinary("mount")
		if not mount:
			raise RuntimeError("The mount utility is not available to prepare /newroot.")
		_run([mount, "-t", "tmpfs", "tmpfs", newroot], log)

		mounted_type = None
		with open("/proc/mounts", "r") as mounts_file:
			for line in mounts_file:
				fields = line.split()
				if len(fields) >= 3 and _decodeMountField(fields[1]) == newroot:
					mounted_type = fields[2]
					break
		if mounted_type != "tmpfs":
			raise RuntimeError("Unable to mount a tmpfs filesystem at /newroot.")

	_clearOfgwriteNewroot(log)


def _stageOfgwriteBinary(source_binary, log):
	_ensureOfgwriteNewroot(log)
	target = "/newroot/ofgwrite_bin"
	shutil.copy2(source_binary, target)
	os.chmod(target, 0o755)
	if not os.access(target, os.X_OK):
		raise RuntimeError("Unable to prepare the ofgwrite executable in /newroot.")
	_writeLog(log, "Prepared ofgwrite executable: %s" % target)
	return target


def _ofgwriteArguments(model, image_dir, layout, features, has_gpt, multiboot=None):
	rootfs_target = layout.get("rootfs_target")
	kernel_target = layout.get("kernel_target")
	args = []

	if multiboot and multiboot.get("enabled"):
		kind = multiboot.get("kind")
		if kind == "dream-gpt":
			if not rootfs_target:
				raise RuntimeError("Dream GPT MultiBoot slot 1 rootfs target is missing.")
			args.extend(("-r" + rootfs_target, "-a"))
		elif multiboot.get("rootsubdir") and multiboot.get("kernelpolicy") == "slot1":
			if not rootfs_target or not kernel_target:
				raise RuntimeError("The shared-kernel MultiBoot slot 1 rootfs/kernel targets are incomplete.")
			current_slot = multiboot.get("current_slot")
			if current_slot is None:
				raise RuntimeError("The currently running MultiBoot slot is unknown; refusing to update the shared kernel.")
			rootfs_arg = "-r" if multiboot.get("ubi") else "-r" + rootfs_target
			args.extend((rootfs_arg, "-c%s" % current_slot, "-m1", "-k" + kernel_target))
		elif model in ("dm7080", "dm820"):
			if not rootfs_target:
				raise RuntimeError("DM7080/DM820 MultiBoot slot 1 rootfs target is missing.")
			if multiboot.get("rootsubdir"):
				current_slot = multiboot.get("current_slot")
				if current_slot is None:
					raise RuntimeError("The currently running DM7080/DM820 MultiBoot slot is unknown.")
				rootfs_arg = "-r" if multiboot.get("ubi") else "-r" + rootfs_target
				args.extend((rootfs_arg, "-c%s" % current_slot, "-m1"))
				if "dream-kernel-a" in features and multiboot.get("shared_kernel"):
					args.append("-k")
			elif "dream-kernel-a" in features:
				args.extend(("-r", "-k"))
			else:
				args.append("-r" if multiboot.get("ubi") else "-r" + rootfs_target)
		elif kind == "chkroot":
			if not rootfs_target:
				raise RuntimeError("Chkroot MultiBoot slot 1 rootfs target is missing.")
			current_slot = multiboot.get("current_slot")
			if current_slot is None:
				raise RuntimeError("The currently running Chkroot slot is unknown.")
			rootfs_arg = "-r" if multiboot.get("ubi") else "-r" + rootfs_target
			args.extend((rootfs_arg, "-c%s" % current_slot, "-m1"))
			if multiboot.get("shared_kernel"):
				if kernel_target:
					args.append("-k" + kernel_target)
				else:
					raise RuntimeError("Slot 1 uses a shared kernel, but its kernel target could not be identified safely.")
		elif kind == "startup":
			if not rootfs_target:
				raise RuntimeError("MultiBoot slot 1 rootfs target is missing.")
			if multiboot.get("rootsubdir"):
				args.extend(("-r", "-k", "-m1"))
			else:
				if not kernel_target:
					raise RuntimeError("MultiBoot slot 1 kernel target is missing.")
				rootfs_arg = "-r" if multiboot.get("ubi") else "-r" + rootfs_target
				args.extend((rootfs_arg, "-k" + kernel_target, "-m0"))
		else:
			raise RuntimeError("Unsupported detected MultiBoot layout: %s" % kind)

		args.append(image_dir)
		return args

	if model in ("dreamone", "dreamtwo"):
		if not rootfs_target:
			raise RuntimeError("Unable to identify the internal rootfs target for this Dreambox partition layout.")
		if has_gpt:
			args.extend(("-r" + rootfs_target, "-a"))
		else:
			if not kernel_target:
				raise RuntimeError("The kernel target is missing for this Dreambox partition layout.")
			args.extend(("-r" + rootfs_target, "-k" + kernel_target))
	elif model in ("dm7080", "dm820"):
		if "dream-kernel-a" in features:
			args.extend(("-r", "-k"))
		else:
			if not rootfs_target:
				raise RuntimeError("Unable to identify the rootfs target for this DM7080/DM820 kernel layout.")
			args.append("-r" + rootfs_target)
	else:
		if kernel_target and rootfs_target and kernel_target == rootfs_target:
			args.append("-r")
		else:
			args.append("-r" + rootfs_target if rootfs_target else "-r")
			args.append("-k" + kernel_target if kernel_target else "-k")

	args.append(image_dir)
	return args

def _runWorker(job_path):
	log = sys.stdout
	started = time.time()

	try:
		_writeLog(log, "\n========== BackupFlash ofgwrite flash ==========")
		_writeLog(log, "WORKER PROCESS STARTED")
		_writeLog(log, "Worker script: %s" % PLUGIN_FILE)
		_writeLog(log, "Job file: %s" % job_path)
		_writeLog(log, "Python: %s" % sys.version.replace("\n", " "))
		_writeLog(log, "Python executable: %s" % sys.executable)
		_writeLog(log, "Effective UID: %s" % os.geteuid())
		_writeLog(log, "System: %s" % repr(os.uname()))
		_writeLog(log, "PATH: %s" % os.environ.get("PATH", ""))

		with open(job_path, "r") as job_file:
			job = json.load(job_file)
		_writeLog(log, "Flash job: %s" % repr(job))
		write_enabled = bool(job.get("write", False))

		if os.geteuid() != 0:
			raise RuntimeError("The flash worker must run as root.")

		model = job.get("model")
		if model not in SUPPORTED_MODELS:
			raise RuntimeError("Unsupported receiver model: %s" % model)

		image_path = os.path.abspath(job.get("image_path", ""))
		workdir = os.path.abspath(job.get("workdir", ""))
		if not os.path.isfile(image_path) or os.path.islink(image_path):
			raise RuntimeError("The selected image is unavailable or is a symbolic link.")
		if not os.path.isdir(workdir) or os.path.islink(workdir):
			raise RuntimeError("The temporary working directory is unavailable.")
		if not os.path.basename(workdir).startswith((".backupflash-flash-", "backupflash-flash-")):
			raise RuntimeError("Invalid temporary working directory.")
		if os.path.realpath(workdir) != workdir:
			raise RuntimeError("The temporary working directory resolves through a symbolic link.")

		allowed_parents = [os.path.realpath("/tmp"), os.path.realpath(os.path.dirname(image_path))]
		if os.path.dirname(workdir) not in allowed_parents:
			raise RuntimeError("The temporary working directory is outside the approved locations.")

		_writeLog(log, "Receiver model: %s" % model)
		_writeLog(log, "Selected image: %s (%s bytes)" % (image_path, os.path.getsize(image_path)))
		_writeLog(log, "Receiver architecture: %s" % os.uname()[4])
		layout = _getFlashLayout(model, log)
		features = []
		if model in ("dm7080", "dm820"):
			features = _ofgwriteFeatures(_ofgwriteBinary(model), log)
		multiboot = _detectMultiBoot(model, layout, features, log)
		has_gpt = False
		if model in ("dreamone", "dreamtwo") and layout.get("rootfs_target"):
			has_gpt = _hasGpt(layout.get("rootfs_target"), log)
		if multiboot and multiboot.get("kind") == "dream-gpt":
			has_gpt = True

		if layout.get("rootfs_target"):
			_validateOfgwriteTarget(layout.get("rootfs_target"), "rootfs", log, layout.get("rootfs_source"))
		if layout.get("kernel_target") and layout.get("kernel_target") != layout.get("rootfs_target"):
			if not ("dream-kernel-a" in features and model in ("dm7080", "dm820")):
				_validateOfgwriteTarget(layout.get("kernel_target"), "kernel", log, layout.get("kernel_source"))
		_checkSourceNotTarget(image_path, layout)
		if image_path.lower().endswith(".zip"):
			_checkZipModel(model, job.get("zip_model"), log)

		source_binary = _ofgwriteBinary(model)
		_writeLog(log, "Selected ofgwrite binary: %s" % source_binary)
		image_dir = _prepareOfgwriteImage(job, log)
		rootfs_file = None
		for name in os.listdir(image_dir):
			if name.lower() in ("rootfs.tar.xz", "rootfs.tar.bz2", "rootfs-one.tar.bz2", "rootfs-two.tar.bz2"):
				rootfs_file = os.path.join(image_dir, name)
				break
		if not rootfs_file:
			raise RuntimeError("The staged rootfs archive was not found.")
		_checkRootfsArchiveSize(rootfs_file, log)
		arguments = _ofgwriteArguments(model, image_dir, layout, features, has_gpt, multiboot)

		if not write_enabled:
			_writeLog(log, "PHASE: validating image and flash targets")
			writer = _stageOfgwriteBinary(source_binary, log)
			dry_run = [writer, "-n"] + arguments
			_writeLog(log, "Running read-only ofgwrite preflight: %s" % " ".join(dry_run))
			_run(dry_run, log)
			_writeLog(log, "ofgwrite preflight passed; no flash writes were performed.")
			_writeLog(log, "PREFLIGHT ONLY: waiting for user approval before any flash write.")
			_writeLog(log, "WORKER RESULT: PREFLIGHT SUCCESS (%.2f seconds)" % (time.time() - started))
			return 0

		_writeLog(log, "PHASE: starting internal flash")
		writer = _stageOfgwriteBinary(source_binary, log)
		command = [writer] + arguments
		ofgwrite_log = os.path.join(workdir, "ofgwrite.log")
		_writeLog(log, "Starting ofgwrite: %s" % " ".join(command))
		_writeLog(log, "OFGWRITE NOTE: output is redirected to a file so the detached process is not tied to the Enigma2 console pipe.")
		_run(command, log, output_path=ofgwrite_log)

		_writeLog(log, "OFGWRITE PARENT EXITED: the detached ofgwrite process may still be flashing.")
		_writeLog(log, "OFGWRITE output log: %s" % ofgwrite_log)
		_writeLog(log, "WORKER RESULT: OFGWRITE HANDOFF (not flash completion) (%.2f seconds)" % (time.time() - started))
		return 0

	except Exception as error:
		_writeLog(log, "FLASH ERROR TYPE: %s" % error.__class__.__name__)
		_writeLog(log, "FLASH ERROR: %s" % str(error))
		_writeLog(log, "TRACEBACK BEGIN")
		_writeLog(log, traceback.format_exc())
		_writeLog(log, "TRACEBACK END")
		_writeLog(log, "WORKER RESULT: FAILED (%.2f seconds)" % (time.time() - started))
		return 1

	finally:
		try:
			_writeLog(log, "WORKER PROCESS END")
		except Exception:
			pass


def _workerMain():
	if len(_SCRIPT_ARGS) != 3 or _SCRIPT_ARGS[1] != "--worker":
		return 2
	return _runWorker(_SCRIPT_ARGS[2])


if __name__ == "__main__":
	sys.exit(_workerMain())
