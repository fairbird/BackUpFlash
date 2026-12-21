#!/usr/bin/python
# -*- coding: utf-8 -*-
# RAED (c) 2026

from __future__ import unicode_literals

import datetime
import importlib
import os
import pkgutil
import socket

from twisted.web import server, resource
from twisted.internet import reactor

from Components.config import config, ConfigSelection
from Tools.Directories import fileExists

from .bftools import getmDevices, getboxtype

WEBPORT = 1001
boxtype = getboxtype()
_WEB_PAGES = None
_session = None


def getLocalIP():
	try:
		s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
		s.connect(("8.8.8.8", 80))
		ip = s.getsockname()[0]
		s.close()
		return ip
	except:
		return "127.0.0.1"


def setWebSession(session):
	global _session
	_session = session


def getWebSession():
	return _session


def getDateTime():
	return datetime.datetime.now().strftime('%Y-%m-%d-%H-%M')


def getCompressionValue():
	if config.backupflashe.image_format.value == "xz":
		return config.backupflashe.xzcompression.value
	return config.backupflashe.bz2compression.value


def ensureDevicePathConfig():
	if not hasattr(config.backupflashe, 'device_path'):
		devices = getmDevices()
		config.backupflashe.device_path = ConfigSelection(choices=devices if devices else [("", "")])
	return config.backupflashe.device_path


def getConfiguredDevicePath():
	return ensureDevicePathConfig().value


def detectExternalImagesPath():
	if os.path.isdir("/media/ba/ba"):
		return "/media/ba/ba"
	if os.path.isdir("/media/at"):
		return "/media/at"
	if os.path.isdir("/media/egamiboot/EgamiBootI"):
		return "/media/egamiboot/EgamiBootI"
	if fileExists("/proc/mounts"):
		for line in open("/proc/mounts"):
			if "/dev/sd" in line or "/dev/disk/by-uuid/" in line or "/dev/mmc" in line:
				parts = line.split()[1].replace("\\040", " ").split(",")
				for dirName in parts:
					if os.path.isdir(dirName + "/open-multiboot"):
						return dirName + "/open-multiboot"
					elif os.path.isdir(dirName + "/ImageBoot"):
						return dirName + "/ImageBoot"
	return ""


PAGE_HEAD = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BackupFlash</title>
<style>
* { box-sizing:border-box; }
body {
	font-family: 'Segoe UI', sans-serif;
	margin:0;
	min-height:100vh;
	color:#eee;
	background: linear-gradient(135deg, #1e3c72 0%, #2a5298 40%, #0f2027 100%);
	background-attachment: fixed;
	padding:30px 15px 60px;
}
.wrap {
	max-width:900px;
	margin:0 auto;
	padding:25px 30px;
	background: rgba(255,255,255,0.08);
	backdrop-filter: blur(16px);
	-webkit-backdrop-filter: blur(16px);
	border: 1px solid rgba(255,255,255,0.15);
	border-radius: 18px;
	box-shadow: 0 8px 32px rgba(0,0,0,0.4);
}
.header { display:flex; justify-content:space-between; align-items:flex-start; border-bottom:1px solid #333; padding-bottom:15px; margin-bottom:15px; }
.header h1 { margin:0; font-size:28px; font-weight:normal; color:#fff; }
.header .clock { text-align:right; }
.header .clock .time { font-size:34px; color:#fff; }
.header .clock .date { font-size:16px; color:#3584ba; }
.nav { margin-bottom:25px; display:flex; gap:20px; flex-wrap:wrap; }
.nav a { color:#0af; text-decoration:none; font-size:15px; }
.nav a:hover { text-decoration:underline; }
h2 { color:#0af; border-bottom:1px solid #333; padding-bottom:5px; }
select, input[type=text], button { padding:8px; font-size:14px; margin:5px 0; width:100%; background:rgba(255,255,255,0.08); color:#eee; border:1px solid rgba(255,255,255,0.2); border-radius:8px; backdrop-filter: blur(4px); }
select option { background:#1e2a3a; color:#eee; }
button { background:#0af; color:#fff; border:none; cursor:pointer; margin-top:30px; display:block; }
pre { background:#000; color:#0f0; padding:10px; height:400px; overflow:auto; border-radius:4px; }
a { color:#0af; }
.item { border-bottom:1px solid #333; padding:8px 0; display:flex; justify-content:space-between; align-items:center; }
label { display:block; margin-top:10px; color:#aaa; }
.grid { display:flex; flex-wrap:wrap; gap:30px; justify-content:center; margin-top:30px; }
.tile { display:flex; flex-direction:column; align-items:center; text-decoration:none; width:130px; }
.tile .icon { width:100px; height:100px; border-radius:50%; display:flex; align-items:center; justify-content:center; font-size:44px; margin-bottom:10px; border:3px solid transparent; }
.tile:hover .icon { border-color:#0af; }
.tile .label { color:#fff; font-size:16px; text-align:center; }
.footer { position:fixed; bottom:0; left:0; right:0; background:#000c; padding:10px 20px; font-size:14px; color:#0f0; display:flex; justify-content:space-between; align-items:center; }
.footer select { width:auto; margin:0; padding:4px 8px; font-size:13px; }
</style>
<script>
function tick() {
	var d = new Date();
	var hh = ('0'+d.getHours()).slice(-2);
	var mm = ('0'+d.getMinutes()).slice(-2);
	document.getElementById('clocktime').textContent = hh+':'+mm;
	var days=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
	var months=['January','February','March','April','May','June','July','August','September','October','November','December'];
	document.getElementById('clockdate').textContent = days[d.getDay()]+' '+d.getDate()+' '+months[d.getMonth()]+' '+d.getFullYear();
}
setInterval(tick, 1000);
window.onload = tick;
</script>
</head>
<body>
<div class="wrap">
<div class="header">
<h1><a href="/" style="color:#fff; text-decoration:none;">🏠</a> BackupFlash</h1>
<div class="clock"><div class="time" id="clocktime">--:--</div><div class="date" id="clockdate"></div></div>
</div>
"""

PAGE_FOOT = """
</div>
<div class="footer">
<select id="fontsize" onchange="setFontSize(this.value)">
<option value="85">%s</option>
<option value="100">%s</option>
<option value="115">%s</option>
<option value="130">%s</option>
</select>
<span>BackupFlash Web UI</span>
</div>
<script>
function setFontSize(val) {
	document.body.style.zoom = val + "%%";
	localStorage.setItem('bf_fontsize', val);
}
(function() {
	var saved = localStorage.getItem('bf_fontsize') || '100';
	document.getElementById('fontsize').value = saved;
	setFontSize(saved);
})();
</script>
</body>
</html>
""" % (_('Small'), _('Normal'), _('Large'), _('Extra Large'))


def getWebPages():
	global _WEB_PAGES
	if _WEB_PAGES is not None:
		return _WEB_PAGES

	from . import webpages
	pages = []
	used_paths = set()
	for unused, module_name, is_package in pkgutil.iter_modules(webpages.__path__):
		if is_package or module_name.startswith("_"):
			continue
		try:
			module = importlib.import_module(".webpages." + module_name, __package__)
			page = getattr(module, "WEB_PAGE", None)
			if not isinstance(page, dict):
				continue
			if not page.get("enabled", True):
				continue
			path = page.get("path")
			page_class = page.get("resource")
			if path is None or not callable(page_class):
				continue
			path = path.strip("/")
			if path in used_paths:
				print("[BackupFlash Web] Duplicate page path ignored: %s" % path)
				continue
			used_paths.add(path)
			entry = dict(page)
			entry["path"] = path
			entry["resource"] = page_class
			pages.append(entry)
		except Exception as error:
			print("[BackupFlash Web] Unable to load page '%s': %s" % (module_name, error))

	pages.sort(key=lambda item: item.get("order", 100))
	_WEB_PAGES = pages
	return _WEB_PAGES


def startWebServer():
	root = resource.Resource()
	for page in getWebPages():
		path = page["path"].encode("utf-8")
		root.putChild(path, page["resource"]())
	site = server.Site(root)
	reactor.listenTCP(WEBPORT, site)
