#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import print_function

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from . import flashinternal as flash

try:
	text_type = unicode
except NameError:
	text_type = str


_WEB_JOBS = {}
_WEB_LOCK = threading.RLock()
_ACTIVE_STATES = ("preparing", "checking", "ready", "flashing", "started")


def _text(value):
	if isinstance(value, text_type):
		return value
	if isinstance(value, bytes):
		return value.decode("utf-8", "replace")
	return text_type(value)


def _writeJob(job, job_path):
	with open(job_path, "w") as job_file:
		json.dump(job, job_file)


def _prepareJob(device_path, image_name):
	model = flash._getModel()
	device_path = os.path.realpath(device_path)
	if not os.path.isdir(device_path):
		raise ValueError("The configured image directory is not available.")

	name = os.path.basename(image_name or "")
	if not name or name != image_name or name.startswith("."):
		raise ValueError("Invalid image selection.")

	choices = dict(flash._imageChoices(device_path, model))
	image_path = choices.get(name)
	if not image_path:
		raise ValueError("The selected image does not belong to the configured image directory or receiver model.")

	image_path = os.path.abspath(image_path)
	if os.path.realpath(os.path.dirname(image_path)) != device_path:
		raise ValueError("The selected image is outside the configured image directory.")
	if os.path.islink(image_path) or not os.path.isfile(image_path):
		raise ValueError("The selected image is no longer a regular file.")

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
		"workdir": None,
		"write": False
	}

	if lower.endswith(".zip"):
		member, image_type, member_size, member_model = flash._zipMemberForModel(image_path, model)
		job["image_type"] = image_type
		job["zip_member"] = member
		job["zip_model"] = member_model
		kernel_member = flash._zipKernelMember(image_path, member)
		if not kernel_member:
			raise ValueError("The ZIP image does not contain a kernel payload beside its rootfs archive.")
		job["zip_kernel_member"], kernel_size = kernel_member
		required_space = member_size + kernel_size + flash.WORKSPACE_RESERVE_BYTES
	else:
		job["kernel_path"] = flash._findKernelFile(os.path.dirname(image_path), model)
		image_size = os.path.getsize(image_path)
		if not job["kernel_path"]:
			if model not in ("dm900", "dm920"):
				raise ValueError("A matching kernel.bin file is required beside the selected rootfs image.")
			if not hasattr(flash, "_extractKernelFromTarball"):
				raise ValueError("The installed flash worker does not support extracting the kernel from this TAR image.")
			job["kernel_from_archive"] = True
			required_space = image_size + 64 * 1024 * 1024 + flash.WORKSPACE_RESERVE_BYTES
		else:
			required_space = image_size + os.path.getsize(job["kernel_path"]) + flash.WORKSPACE_RESERVE_BYTES

	workdir = flash._createWorkdir(image_path, required_space)
	try:
		job["workdir"] = workdir
		job_path = os.path.join(workdir, "flash-job.json")
		_writeJob(job, job_path)

		marker = os.path.join(workdir, "flash-progress.marker")
		with open(marker, "w") as marker_file:
			marker_file.write("BackupFlash web internal flash operation\n")
	except Exception:
		flash._removeWorkdir(workdir, image_path)
		raise

	return job, job_path


def listFlashImages(device_path):
	if not device_path:
		return []
	model = flash._getModel()
	return flash._imageChoices(os.path.realpath(device_path), model)


def getActiveFlashToken():
	with _WEB_LOCK:
		return _activeJobLocked()


def _activeJobLocked():
	for token, job in _WEB_JOBS.items():
		if job.get("state") in _ACTIVE_STATES:
			return token
	return None


def _launchWorker(token, phase):
	thread = threading.Thread(target=_workerThread, args=(token, phase))
	thread.setDaemon(True)
	thread.start()


def startFlashPreflight(device_path, image_name):
	with _WEB_LOCK:
		active = _activeJobLocked()
		if active:
			raise RuntimeError("Another internal flash operation is already active.")
		token = uuid.uuid4().hex
		_WEB_JOBS[token] = {
			"token": token,
			"state": "preparing",
			"message": "Preparing the selected image.",
			"image_name": _text(image_name),
			"created": time.time(),
			"updated": time.time(),
			"job": None,
			"job_path": None,
			"log_path": os.path.join(tempfile.gettempdir(), "backupflash-webflash-%s.log" % token)
		}

	try:
		job, job_path = _prepareJob(device_path, image_name)
		with _WEB_LOCK:
			state = _WEB_JOBS[token]
			state["job"] = job
			state["job_path"] = job_path
			state["state"] = "checking"
			state["message"] = "Image prepared. Checking flash targets without writing data."
			state["updated"] = time.time()
		_launchWorker(token, "preflight")
		return token
	except Exception as error:
		with _WEB_LOCK:
			state = _WEB_JOBS[token]
			state["state"] = "failed"
			state["message"] = _text(error)
			state["updated"] = time.time()
		raise


def confirmFlash(token, confirmation):
	if confirmation != "FLASH":
		raise ValueError("Type FLASH exactly to confirm the internal flash operation.")

	with _WEB_LOCK:
		state = _WEB_JOBS.get(token)
		if not state or state.get("state") != "ready":
			raise RuntimeError("The flash job is not ready for confirmation.")
		state["state"] = "flashing"
		state["message"] = "Starting the internal flash operation. Do not power off the receiver."
		state["updated"] = time.time()
	_launchWorker(token, "write")


def cancelFlash(token):
	with _WEB_LOCK:
		state = _WEB_JOBS.get(token)
		if not state or state.get("state") != "ready":
			raise RuntimeError("Only a preflight-approved operation can be cancelled here.")
		job = state.get("job") or {}
		state["state"] = "cancelled"
		state["message"] = "The flash operation was cancelled. No flash data was written."
		state["updated"] = time.time()
	flash._removeWorkdir(job.get("workdir"), job.get("image_path"))


def _workerThread(token, phase):
	with _WEB_LOCK:
		state = _WEB_JOBS.get(token)
		if not state:
			return
		job = dict(state.get("job") or {})
		job_path = state.get("job_path")
		log_path = state.get("log_path")

	if not job or not job_path:
		with _WEB_LOCK:
			state = _WEB_JOBS.get(token)
			if state:
				state["state"] = "failed"
				state["message"] = "The flash job is incomplete."
				state["updated"] = time.time()
		return

	job["write"] = (phase == "write")
	try:
		_writeJob(job, job_path)
		python_name = "python3" if sys.version_info[0] >= 3 else "python"
		python_bin = flash._findBinary(python_name) or sys.executable or "/usr/bin/python"
		command = [python_bin, flash.PLUGIN_FILE, "--worker", job_path]

		mode = "a" if phase == "write" else "w"
		with open(log_path, mode) as log_file:
			log_file.write("\n========== BackupFlash web %s ==========\n" % phase)
			log_file.flush()
			input_file = open(os.devnull, "r")
			try:
				process = subprocess.Popen(
					command,
					stdin=input_file,
					stdout=log_file,
					stderr=subprocess.STDOUT,
					close_fds=True
				)
			finally:
				input_file.close()
			retval = process.wait()

		with _WEB_LOCK:
			state = _WEB_JOBS.get(token)
			if not state:
				return
			state["updated"] = time.time()
			state["worker_result"] = retval
			if phase == "preflight":
				if retval == 0:
					state["state"] = "ready"
					state["message"] = "Preflight passed. No flash data has been written. Review the log, then confirm below to start flashing."
				else:
					state["state"] = "failed"
					state["message"] = "Image or flash target validation failed. No flash data was written. Review the log below."
					cleanup_job = dict(job)
			else:
				if retval == 0:
					state["state"] = "started"
					state["message"] = "The ofgwrite flash process was started successfully. Do not disconnect power or storage. The receiver may reboot automatically. This status confirms handoff, not completion of the flash."
				else:
					state["state"] = "failed"
					state["message"] = "Unable to start the internal flash operation. Keep the receiver powered on and review the log."
		if phase == "preflight" and retval != 0:
			failed_job = locals().get("cleanup_job", job)
			flash._removeWorkdir(failed_job.get("workdir"), failed_job.get("image_path"))
	except Exception as error:
		with _WEB_LOCK:
			state = _WEB_JOBS.get(token)
			if state:
				state["state"] = "failed"
				state["message"] = "Unable to run the flash worker: %s" % _text(error)
				state["updated"] = time.time()


def getFlashStatus(token):
	with _WEB_LOCK:
		state = _WEB_JOBS.get(token)
		if not state:
			return {
				"state": "unknown",
				"message": "The flash job was not found. Open Flash Image again.",
				"log": ""
			}
		result = {
			"state": state.get("state", "unknown"),
			"message": state.get("message", ""),
			"image_name": state.get("image_name", ""),
			"updated": state.get("updated", 0),
			"log_path": state.get("log_path"),
			"ofgwrite_path": os.path.join(
				(state.get("job") or {}).get("workdir", ""), "ofgwrite.log"
			) if (state.get("job") or {}).get("workdir") else None
		}

	log_data = ""
	try:
		with open(result.pop("log_path"), "rb") as log_file:
			log_file.seek(0, os.SEEK_END)
			size = log_file.tell()
			log_file.seek(max(0, size - 24000), os.SEEK_SET)
			log_data = _text(log_file.read())
	except Exception:
		pass

	ofgwrite_path = result.pop("ofgwrite_path", None)
	if ofgwrite_path and os.path.isfile(ofgwrite_path):
		try:
			with open(ofgwrite_path, "rb") as ofgwrite_file:
				ofgwrite_file.seek(0, os.SEEK_END)
				size = ofgwrite_file.tell()
				ofgwrite_file.seek(max(0, size - 16000), os.SEEK_SET)
				ofgwrite_data = _text(ofgwrite_file.read())
			if ofgwrite_data:
				log_data += "\n\n========== OFGWRITE OUTPUT ==========" + "\n" + ofgwrite_data
		except Exception:
			pass

	result["log"] = log_data
	return result
