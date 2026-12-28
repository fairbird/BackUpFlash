#!/usr/bin/python
# -*- coding: utf-8 -*-
# RAED & mfaraj57 (c) 2018 - 2025

from enigma import eTimer, quitMainloop
from Screens.ChoiceBox import ChoiceBox
from Screens.MessageBox import MessageBox
from Screens.VirtualKeyBoard import VirtualKeyBoard
from Screens.Screen import Screen
from Screens.Standby import TryQuitMainloop
from Plugins.Plugin import PluginDescriptor
from Tools.LoadPixmap import LoadPixmap
from Tools.Directories import resolveFilename, fileExists, pathExists, SCOPE_MEDIA, SCOPE_PLUGINS
from Components.FileList import FileList
from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.ScrollLabel import ScrollLabel
from Components.Pixmap import Pixmap
from Components.MenuList import MenuList
from Components.Sources.List import List
from Components.Sources.StaticText import StaticText
from Components.ConfigList import ConfigListScreen
from Components.config import getConfigListEntry, ConfigSubsection, config, ConfigYesNo, ConfigSelection, NoSave, configfile, ConfigText
from os import listdir as os_listdir
import datetime
import os
import shutil
import subprocess
import tempfile

from Plugins.Extensions.backupflashe.tools.skin import *
from Plugins.Extensions.backupflashe.tools.backup import *
from Plugins.Extensions.backupflashe.tools.bftools import *
from Plugins.Extensions.backupflashe.tools.convert import *
from Plugins.Extensions.backupflashe.tools.compat import PY3
from Plugins.Extensions.backupflashe.tools.qr import makeQR
from Plugins.Extensions.backupflashe.tools.Console import Console
from Plugins.Extensions.backupflashe.tools.flashinternal import FlashInternal

from Plugins.Extensions.backupflashe.tools.webui import setWebSession, startWebServer, getLocalIP, WEBPORT

_webserver_started = [False]

def sessionstart(reason, session=None, **kwargs):
	if reason == 0 and session is not None:
		setWebSession(session)
		if not _webserver_started[0]:
			try:
				startWebServer()
				_webserver_started[0] = True
			except:
				pass


BRANDOS = '/var/lib/dpkg/status'  # DreamOS
BAINIT = '/sbin/bainit'
BAINFO = '/.bainfo'

boxtype = getboxtype()

Ver = getversioninfo()

XZ_, PIGZ_, ZIP_, WGET_ = get_package()

config.backupflashe = ConfigSubsection()

config.backupflashe.update = ConfigYesNo(default=True)
config.backupflashe.shutdown = ConfigYesNo(default=False)
config.backupflashe.cleanba = ConfigYesNo(default=False)
config.backupflashe.flashAllow = ConfigYesNo(default=False)
config.backupflashe.Zipcompression = ConfigYesNo(default=False)
config.backupflashe.path_left = ConfigText(default=resolveFilename(SCOPE_MEDIA))
config.backupflashe.showplugin = ConfigText(default="")

image_formats = [('xz', 'xz'), ('bz2', 'bz2')]
config.backupflashe.image_format = ConfigSelection(default="xz", choices=image_formats)
xz_options = []
if boxtype == "dm520":
	xz_options.append(("1", "1"))
	xz_options.append(("2", "2"))
	xz_options.append(("3", "3"))
	xz_options.append(("4", "4"))
else:
	xz_options.append(("1", "1"))
	xz_options.append(("2", "2"))
	xz_options.append(("3", "3"))
	xz_options.append(("4", "4"))
	xz_options.append(("5", "5"))
	xz_options.append(("6", "6"))

config.backupflashe.xzcompression = ConfigSelection(default="1", choices=xz_options)
config.backupflashe.bz2compression = ConfigSelection(default="3", choices=xz_options)

if config.backupflashe.image_format.value == "xz":
	imagecompressionvalue = config.backupflashe.xzcompression.value
else:
	imagecompressionvalue = config.backupflashe.bz2compression.value

k = open("/proc/cmdline", "r")
cmd = k.read()
k.close()

mounted_devices = getmDevices()
getname = getimage_name()
now = datetime.datetime.now()
DATETIME = now.strftime('%Y-%m-%d-%H-%M')

if boxtype == "dm520":
	if cmd.find("root=/dev/sda1") != -1:
		rootfs = "root=/dev/sda1"
	else:
		rootfs = "root=ubi0:dreambox-rootfs"
else:
	rootfs = "root=/dev/mmcblk0"


# Path of images on External Flash checking
searchPaths = []

def initPaths():
	if fileExists("/proc/mounts"):
		for line in open("/proc/mounts"):
			if "/dev/sd" in line or "/dev/disk/by-uuid/" in line or "/dev/mmc" in line:
				Path = line.split()[1].replace("\\040", " ").split(",")
				for dirName in Path:
					if os.path.isdir(dirName + "/open-multiboot"):
						return searchPaths.append(dirName + "/open-multiboot")
					elif os.path.isdir(dirName + "/ImageBoot"):
						return searchPaths.append(dirName + "/ImageBoot")
	return


initPaths()
CHECKBOOT = ''.join(searchPaths).split("/")[-1]

if os.path.isdir("/media/ba/ba"):
	IMAGLISTEPATH = "/media/ba/ba"  # Directory of BarryAllen images
	ExternalImages = True
	TEXT_CHOOSE = _("Images from BarryAllen")
elif os.path.isdir("/media/at"):
	IMAGLISTEPATH = "/media/at"  # Directory of AlanTuring images
	ExternalImages = True
	TEXT_CHOOSE = _("Images from AlanTuring")
elif os.path.isdir("/media/egamiboot/EgamiBootI"):
	IMAGLISTEPATH = "/media/egamiboot/EgamiBootI"  # Directory of Egami images
	ExternalImages = True
	TEXT_CHOOSE = _("Images from AlanTuring")
elif os.path.isdir(''.join(searchPaths)):
	# Directory of OpenMultiboot/NeoBoot images
	IMAGLISTEPATH = ''.join(searchPaths)
	ExternalImages = True
	if CHECKBOOT == "open-multiboot":
		NAMEBOOT = "OpenMultiboot"
	elif CHECKBOOT == "ImageBoot":
		NAMEBOOT = "NeoBoot"
	else:
		NAMEBOOT = "Unknown"
	TEXT_CHOOSE = _("Images from %s" % NAMEBOOT)
else:
	IMAGLISTEPATH = ""  # No Directory of image
	ExternalImages = False
####


class SelectionScreen(Screen, ConfigListScreen):

	def __init__(self, session):
		Screen.__init__(self, session)
		self.skin = SKIN_SelectionScreen
		ConfigListScreen.__init__(self, [], session=session)
		self.session = session
		self.setup_title = _("Select your choose")
		self.setTitle(self.setup_title)

		# Load pixmaps for checkboxes
		if isFullHD() or isUHD():
			self.empty_box = LoadPixmap(resolveFilename(SCOPE_PLUGINS, 'Extensions/backupflashe/buttons/checkbox_empty2.png'))
			self.checked_box = LoadPixmap(resolveFilename(SCOPE_PLUGINS, 'Extensions/backupflashe/buttons/checkbox_checked2.png'))
		else:
			self.empty_box = LoadPixmap(resolveFilename(SCOPE_PLUGINS, 'Extensions/backupflashe/buttons/checkbox_empty.png'))
			self.checked_box = LoadPixmap(resolveFilename(SCOPE_PLUGINS, 'Extensions/backupflashe/buttons/checkbox_checked.png'))

		# Initialize selection states
		self.selection_states = {
			"Menu": False,
			"Channellist": False,
			"Extensions": False
		}

		# Get current config value and update selection states
		self.current_value = config.backupflashe.showplugin.value
		if self.current_value:
			selected_items = self.current_value.split(',')
			for item in selected_items:
				if item in self.selection_states:
					self.selection_states[item] = True

		# Create list of options with their checkbox states
		self.list = []

		# Set up the list component
		self["list"] = List(self.list)

		# Now update the list
		self.updateList()

		# Set up labels
		self["key_green"] = Label(_("Save"))
		self["key_red"] = Label(_("Cancel"))

		# Set up actions
		self["actions"] = ActionMap(["WizardActions", "ColorActions", "MenuActions"], {
			"ok": self.select_option,
			"cancel": self.close,
			"back": self.close,
			"green": self.save
		}, -2)  # Higher priority to ensure OK is captured (DreamOS images need it)

		self.onLayoutFinish.append(self.layoutFinished)

	def layoutFinished(self):
		self.setTitle(self.setup_title)

	def updateList(self):
		# Store the current index before updating the list
		current_index = self["list"].getIndex() or 0
		self.list = []
		choices = [
			("Menu", _("Menu")),
			("Channellist", _("Channellist")),
			("Extensions", _("Extensions"))
		]

		for key, text in choices:
			pixmap = self.checked_box if self.selection_states[key] else self.empty_box
			self.list.append((text, pixmap, key))

		self["list"].setList(self.list)
		# Restore the previous index, ensuring it's within bounds
		if current_index < len(self.list):
			self["list"].setIndex(current_index)
		else:
			self["list"].setIndex(0)  # Fallback to first item if index is out of range

	def select_option(self):
		current = self["list"].getCurrent()
		if current:
			key = current[2]
			self.selection_states[key] = not self.selection_states[key]
			self.updateList()

	def save(self):
		# Save all selected options as comma-separated string
		selected_options = [key for key, state in self.selection_states.items() if state]
		new_value = ','.join(selected_options)
		config.backupflashe.showplugin.value = new_value
		config.backupflashe.showplugin.save()

		if self.current_value != new_value:
			self.session.openWithCallback(self.restart, MessageBox, _("You need to restart GUI\nDo you want to do it now ?!"))
		else:
			self.close(True)

	def restart(self,answer=None):
		if answer:
			self.session.open(TryQuitMainloop, 3)
		else:
			self.close(True)


class Menu_Main(Screen):
	def __init__(self, session):
		global rootfs
		self.session = session
		self.icons_dir = resolveFilename(SCOPE_PLUGINS, 'Extensions/backupflashe/icons')
		self.buttons_dir = resolveFilename(SCOPE_PLUGINS, 'Extensions/backupflashe/buttons')
		if not os.path.exists(self.icons_dir):
			os.makedirs(self.icons_dir)
		self.icon_files = [f for f in os.listdir(self.icons_dir) if f.endswith('.png') and f != 'background-icon.png']
		self.icon_files.sort()
		flash_icon = "flash_image.png"
		if flash_icon in self.icon_files:
			self.icon_files.remove(flash_icon)
			recovery_index = next((index for index, name in enumerate(self.icon_files) if "recovery" in name.lower()), None)
			if recovery_index is None:
				self.icon_files.append(flash_icon)
			else:
				self.icon_files.insert(recovery_index + 1, flash_icon)
		self.num_icons = len(self.icon_files)
		self.selected = 0
		self.page = 0
		self.items_per_page = 8
		skin_str = ""
		if isUHD():
			skin_str = '<screen name="Menu_Main" position="0,0" size="2560,1440" flags="wfNoBorder" backgroundColor="#16000000">\n'
			skin_str += '<widget name="title_label" position="65,30" size="1100,80" font="Regular;60" halign="left" valign="center" foregroundColor="#ffffff" backgroundColor="#16000000" transparent="1"/>\n'
			skin_str += '<widget source="global.CurrentTime" render="Label" position="1690,20" size="800,85" font="Regular;80" halign="right" valign="center" foregroundColor="#ffffff" backgroundColor="#16000000" transparent="1">\n'
			skin_str += '  <convert type="ClockToText">Format:%H:%M</convert>\n'
			skin_str += '</widget>\n'
			skin_str += '<widget source="global.CurrentTime" render="Label" position="1690,110" size="800,55" font="Regular;45" halign="right" valign="center" foregroundColor="#003584ba" backgroundColor="#16000000" transparent="1">\n'
			skin_str += '  <convert type="ClockToText">Format:%a %d %B %Y</convert>\n'
			skin_str += '</widget>\n'
			skin_str += '<widget name="lab1" position="35,1260" size="1860,150" font="Regular;40" valign="center" foregroundColor="#0000ff00" backgroundColor="#16000000" transparent="1" zPosition="1"/>\n'
			skin_str += '<widget name="help_label" position="65,235" size="2430,70" font="Regular;48" halign="center" valign="center" foregroundColor="#00ffc435" backgroundColor="#00000000" transparent="1"/>\n'
			skin_str += '<widget name="weburl" position="1900,1260" size="640,150" font="Regular;32" halign="right" valign="center" foregroundColor="#0000ff00" backgroundColor="#16000000" transparent="1" zPosition="1"/>\n'
			skin_str += '<widget name="qrcode" position="2300,1080" size="150,150" zPosition="2" scale="1" alphatest="blend"/>\n'
			max_cols = 4
			for i in range(8):
				row = i // max_cols
				col = i % max_cols
				start_x = (2560 - (max_cols * 440)) // 2
				x_pos = start_x + (col * 440)
				y_pos = 360 + (row * 440)
				skin_str += '<widget name="cursor_%s" position="%s,%s" size="370,400" zPosition="1" pixmap="%s/background-icon.png" scale="1" alphatest="blend" transparent="1"/>\n' % (i, x_pos-50, y_pos-35, self.buttons_dir)
				skin_str += '<widget name="icon_%s" position="%s,%s" size="260,260" zPosition="2" scale="1" alphatest="blend" transparent="1"/>\n' % (i, x_pos, y_pos)
				skin_str += '<widget name="label_%s" position="%s,%s" size="370,65" font="Regular;45" halign="center" valign="center" foregroundColor="#ffffff" backgroundColor="#00000000" zPosition="3" transparent="1"/>\n' % (i, x_pos-50, y_pos+275)
			skin_str += '</screen>'
		elif isFullHD():
			skin_str = '<screen name="Menu_Main" position="0,0" size="1920,1080" flags="wfNoBorder" backgroundColor="#16000000">\n'
			skin_str += '<widget name="title_label" position="50,20" size="800,60" font="Regular;45" halign="left" valign="center" foregroundColor="#ffffff" backgroundColor="#16000000" transparent="1"/>\n'
			skin_str += '<widget source="global.CurrentTime" render="Label" position="1270,15" size="600,65" font="Regular;60" halign="right" valign="center" foregroundColor="#ffffff" backgroundColor="#16000000" transparent="1">\n'
			skin_str += '  <convert type="ClockToText">Format:%H:%M</convert>\n'
			skin_str += '</widget>\n'
			skin_str += '<widget source="global.CurrentTime" render="Label" position="1270,80" size="600,40" font="Regular;32" halign="right" valign="center" foregroundColor="#003584ba" backgroundColor="#16000000" transparent="1">\n'
			skin_str += '  <convert type="ClockToText">Format:%a %d %B %Y</convert>\n'
			skin_str += '</widget>\n'
			skin_str += '<widget name="lab1" position="25,950" size="1397,115" font="Regular;30" valign="center" foregroundColor="#0000ff00" backgroundColor="#16000000" transparent="1" zPosition="1"/>\n'
			skin_str += '<widget name="help_label" position="50,165" size="1820,60" font="Regular;35" halign="center" valign="center" foregroundColor="#00ffc435" backgroundColor="#00000000" transparent="1"/>\n'
			skin_str += '<widget name="weburl" position="1430,950" size="480,115" font="Regular;24" halign="right" valign="center" foregroundColor="#0000ff00" backgroundColor="#16000000" transparent="1" zPosition="1"/>\n'
			skin_str += '<widget name="qrcode" position="1680,790" size="140,140" zPosition="2" scale="1" alphatest="blend"/>\n'
			max_cols = 4
			for i in range(8):
				row = i // max_cols
				col = i % max_cols
				start_x = (1920 - (max_cols * 330)) // 2
				x_pos = start_x + (col * 330)
				y_pos = 270 + (row * 330)
				skin_str += '<widget name="cursor_%s" position="%s,%s" size="280,300" zPosition="1" pixmap="%s/background-icon.png" scale="1" alphatest="blend" transparent="1"/>\n' % (i, x_pos-40, y_pos-25, self.buttons_dir)
				skin_str += '<widget name="icon_%s" position="%s,%s" size="200,200" zPosition="2" scale="1" alphatest="blend" transparent="1"/>\n' % (i, x_pos, y_pos)
				skin_str += '<widget name="label_%s" position="%s,%s" size="280,50" font="Regular;34" halign="center" valign="center" foregroundColor="#ffffff" backgroundColor="#00000000" zPosition="3" transparent="1"/>\n' % (i, x_pos-40, y_pos+205)
			skin_str += '</screen>'
		else:
			skin_str = '<screen name="Menu_Main" position="0,0" size="1280,720" flags="wfNoBorder" backgroundColor="#16000000">\n'
			skin_str += '<widget name="title_label" position="30,15" size="600,45" font="Regular;32" halign="left" valign="center" foregroundColor="#ffffff" backgroundColor="#16000000" transparent="1"/>\n'
			skin_str += '<widget source="global.CurrentTime" render="Label" position="850,10" size="400,45" font="Regular;42" halign="right" valign="center" foregroundColor="#ffffff" backgroundColor="#16000000" transparent="1">\n'
			skin_str += '  <convert type="ClockToText">Format:%H:%M</convert>\n'
			skin_str += '</widget>\n'
			skin_str += '<widget source="global.CurrentTime" render="Label" position="850,55" size="400,30" font="Regular;22" halign="right" valign="center" foregroundColor="#003584ba" backgroundColor="#16000000" transparent="1">\n'
			skin_str += '  <convert type="ClockToText">Format:%a %d %B %Y</convert>\n'
			skin_str += '</widget>\n'
			skin_str += ' <widget name="lab1" position="30,680" size="840,30" font="Regular;24" valign="center" foregroundColor="#0000ff00" backgroundColor="#16000000" transparent="1"/>\n'
			skin_str += ' <widget name="help_label" position="30,110" size="1220,42" font="Regular;24" halign="center" valign="center" foregroundColor="#00ffc435" backgroundColor="#00000000" transparent="1"/>\n'
			skin_str += ' <widget name="weburl" position="880,680" size="390,30" font="Regular;18" halign="right" valign="center" foregroundColor="#0000ff00" backgroundColor="#16000000" transparent="1"/>\n'
			skin_str += ' <widget name="qrcode" position="1100,540" size="130,130" zPosition="2" scale="1" alphatest="blend"/>\n'
			max_cols = 4
			for i in range(8):
				row = i // max_cols
				col = i % max_cols
				start_x = (1280 - (max_cols * 220)) // 2
				x_pos = start_x + (col * 220)
				y_pos = 180 + (row * 220)
				skin_str += '<widget name="cursor_%s" position="%s,%s" size="180,205" zPosition="1" pixmap="%s/background-icon.png" scale="1" alphatest="blend" transparent="1"/>\n' % (i, x_pos-25, y_pos-15, self.buttons_dir)
				skin_str += '<widget name="icon_%s" position="%s,%s" size="130,130" zPosition="2" scale="1" alphatest="blend" transparent="1"/>\n' % (i, x_pos, y_pos)
				skin_str += '<widget name="label_%s" position="%s,%s" size="180,40" font="Regular;24" halign="center" valign="center" foregroundColor="#ffffff" backgroundColor="#00000000" zPosition="3" transparent="1"/>\n' % (i, x_pos-25, y_pos+135)
			skin_str += '</screen>'
		self.skin = skin_str
		Screen.__init__(self, session)
		Menu_Main._instance = self
		title_text = "BackupFlash V " + str(Ver)
		self["title_label"] = Label(title_text)
		for i in range(8):
			self["cursor_" + str(i)] = Pixmap()
			self["icon_" + str(i)] = Pixmap()
			self["label_" + str(i)] = Label("")
			self["cursor_" + str(i)].hide()
		self["actions"] = ActionMap(["DirectionActions", "OkCancelActions"], {
			"right": self.actionRight,
			"left": self.actionLeft,
			"up": self.actionUp,
			"down": self.actionDown,
			"ok": self.actionOk,
			"cancel": self.close,
		}, -1)
		self["help_label"] = Label("")
		self["lab1"] = Label("")
		self["weburl"] = Label("")
		self["qrcode"] = Pixmap()
		self["qrcode"].hide()
		self.deviceok = True
		self.new_version = Ver
		self.timer = eTimer()
		self.timer.start(6, 1)
		try:
			self.timer.callback.append(self.updateList)
		except:
			self.timer_conn = self.timer.timeout.connect(self.updateList)
		self.onLayoutFinish.append(self.layoutFinished)

	def createSummary(self):
		return Menu_MainSummary

	def updateDisplay(self):
		start_idx = self.page * 8
		for i in range(8):
			current_idx = start_idx + i
			if current_idx < self.num_icons:
				icon_path = os.path.join(self.icons_dir, self.icon_files[current_idx])
				self["icon_" + str(i)].instance.setPixmapFromFile(icon_path)
				self["icon_" + str(i)].show()
				name = self.icon_files[current_idx].replace('.png', '').replace('_', ' ').title()
				self["label_" + str(i)].setText(name)
				self["label_" + str(i)].show()
				if current_idx == self.selected:
					self["cursor_" + str(i)].show()
				else:
					self["cursor_" + str(i)].hide()
			else:
				self["icon_" + str(i)].hide()
				self["label_" + str(i)].hide()
				self["cursor_" + str(i)].hide()
		self.updateIconHelp()
		self.updateSummaryText()

	def updateIconHelp(self):
		help_texts = {
			"backup_image": _("This option to create a backup of the current internal image or an external image."),
			"flash_image": _("This option to select an image and flash it to the internal flash."),
			"convert_image": _("This option to convert a compressed image to ZIP format."),
			"download_image": _("This option to browse image teams and download an image."),
			"recovery_mode": _("This option to reboot the receiver into Recovery Mode."),
			"setup": _("This option to configure the backup path, compression, online updates and other plugin settings."),
			"log": _("This option to view the BackupFlash operation log.")
		}

		if 0 <= self.selected < self.num_icons:
			icon_name = os.path.splitext(self.icon_files[self.selected])[0].lower()
			self["help_label"].setText(help_texts.get(icon_name, ""))
		else:
			self["help_label"].setText("")

	def updateSummaryText(self):
		if self.num_icons > 0 and 0 <= self.selected < self.num_icons:
			name = self.icon_files[self.selected].replace('.png', '').replace('_', ' ').title()
		else:
			name = "BackupFlash"
		for summary in self.summaries:
			if "entry" in summary:
				summary["entry"].setText(name)

	def actionRight(self):
		if self.deviceok:
			self.right()

	def actionLeft(self):
		if self.deviceok:
			self.left()

	def actionUp(self):
		if self.deviceok:
			self.up()

	def actionDown(self):
		if self.deviceok:
			self.down()

	def actionOk(self):
		if self.deviceok:
			self.ok()

	def updateCursor(self):
		self.page = self.selected // 8
		self.updateDisplay()

	def right(self):
		if self.num_icons > 0:
			self.selected += 1
			if self.selected >= self.num_icons:
				self.selected = 0
			self.updateCursor()

	def left(self):
		if self.num_icons > 0:
			self.selected -= 1
			if self.selected < 0:
				self.selected = self.num_icons - 1
			self.updateCursor()

	def up(self):
		if self.num_icons > 0:
			self.selected -= 4
			if self.selected < 0:
				rem = self.num_icons % 4
				if rem == 0:
					rem = 4
				last_row_start = ((self.num_icons - 1) // 4) * 4
				col = (self.selected + 4) % 4
				target = last_row_start + col
				if target >= self.num_icons:
					target = self.num_icons - 1
				self.selected = target
			self.updateCursor()

	def down(self):
		if self.num_icons > 0:
			self.selected += 4
			if self.selected >= self.num_icons:
				self.selected = self.selected % 4
				if self.selected >= self.num_icons:
					self.selected = 0
			self.updateCursor()

	def updateList(self):
		dellog()
		if len(mounted_devices) > 0:
			self.deviceok = True
			config.backupflashe.device_path = ConfigSelection(choices=mounted_devices)
			self["lab1"].setText(_("Detecting mounted devices (%s)" % config.backupflashe.device_path.value))
			self.updateDisplay()
		else:
			self["lab1"].setText(_("Sorry no device mounted found.\nPlease check your media in devices manager."))
			self.deviceok = False
			for i in range(8):
				self["cursor_" + str(i)].hide()
				self["icon_" + str(i)].hide()
				self["label_" + str(i)].hide()

	def layoutFinished(self):
		try:
			url = "http://%s:%s/" % (getLocalIP(), WEBPORT)
			self["weburl"].setText("Web UI: " + url)
			if url.startswith("http://127.0.0.1:"):
				self["qrcode"].hide()
			else:
				try:
					makeQR(url, "/tmp/backupflash_qr.png")
					self["qrcode"].instance.setPixmapFromFile("/tmp/backupflash_qr.png")
					self["qrcode"].show()
				except:
					self["qrcode"].hide()
		except:
			pass
		if config.backupflashe.update.value:
			self.checkupdates()
		missing = []
		if not XZ_:
			missing.append("xz")
		if not PIGZ_:
			missing.append("pigz")
		if not ZIP_:
			missing.append("p7zip or 7zip")
		if not WGET_:
			missing.append("wget")
		if missing:
			self.msg_timer = eTimer()
			try:
				self.msg_timer.callback.append(self.showMissingPackages)
			except:
				self.msg_timer_conn = self.msg_timer.timeout.connect(self.showMissingPackages)
			self.msg_timer.start(100, True)

	def showMissingPackages(self):
		missing = []
		if not XZ_:
			logdata("Missing packages", "xz")
			missing.append("xz")
		if not PIGZ_:
			logdata("Missing packages", "pigz")
			missing.append("pigz")
		if not ZIP_:
			logdata("Missing packages", "p7zip or 7zip")
			missing.append("p7zip or 7zip")
		if not WGET_:
			logdata("Missing packages", "wget")
			missing.append("wget")
		if missing:
			message = "These packages are not installed:\n\n" + "\n".join("- %s" % pkg for pkg in missing)
		else:
			message = "All required packages are installed."
		message += "\n\nBackup or Convert or Download images may not work.\n\nLook in '/tmp/backupflash.log' for missing packages."
		self.session.open(MessageBox, message, MessageBox.TYPE_INFO, timeout=8)

	def ok(self):
		if self.num_icons == 0:
			return
		selected_icon = self.icon_files[self.selected].replace('.png', '').lower()
		if 'setup' in selected_icon:
			self.session.open(Setup_Menu)
		elif 'backup' in selected_icon or 'blackup' in selected_icon:
			self.BackUpListSelect()
		elif 'download' in selected_icon:
			self.imagedownload()
		elif 'convert' in selected_icon:
			self.convertimage()
		elif 'recovery' in selected_icon:
			self.recovery()
		elif selected_icon == "flash_image":
			self.doFlash()
		elif 'log' in selected_icon:
			self.showLog()
		else:
			logdata("No matching action found for: " + str(selected_icon))

	def showLog(self):
		self.session.open(Console, title=_("BackupFlash Log"), cmdlist=["cat %s" % logfile])

	def doFlash(self):
		if not self.deviceok:
			return
		message = _(
			"WARNING!\n\n"
			"This operation will erase the image currently installed in the internal flash "
			"and replace it with a new image.\n\n"
			"External storage devices and their contents will not be erased.\n\n"
			"Do you want to continue?"
		)
		self.session.openWithCallback(
			self.flashImageWarningDone,
			MessageBox,
			message,
			MessageBox.TYPE_YESNO,
			default=False,
			timeout=0
		)

	def flashImageWarningDone(self, answer):
		if not answer:
			return
		device_path = config.backupflashe.device_path.value
		FlashInternal(self.session, device_path)

	def BackUpListSelect(self):
		list = []
		list.append(("Backup Current Image", "Do Backup From Current Flash image"))
		if ExternalImages == True:
			list.append(("Backup External Image", "Do Backup From External Flash image"))
		self.session.openWithCallback(self.BackUpSelect, ChoiceBox, _('Select Backup Option'), list)


	def BackUpSelect(self, select):
		if select:
			if select[0] == "Backup External Image":  # BackUp External Flash
				self.session.openWithCallback(self.askForTarget, ChoiceBox, _("%s") % TEXT_CHOOSE, self.imagelistbackup())
			else:  # BackUp Internal Flash
				self.nameBackUp()
		else:
			self.close()

# BackUp Internal Flash
	def nameBackUp(self):
		imagename = '%s-%s-%s' % (getname, boxtype, DATETIME)
		self.session.openWithCallback(self.doBackUpInt, VirtualKeyBoard, title=_(
			"Please Enter Name For Backup Image"), text="%s" % imagename)

	def doBackUpInt(self, target):
		if target == None:
			return
		else:
			configfile.save()
			if self.deviceok:
				try:
					image_name = target
					device_path = config.backupflashe.device_path.value
					free_mb = getFreeSpaceMB(device_path)
					if free_mb < 400:
						self.session.open(MessageBox, _("The selected path contains only (%s) free space\n\nThe required space must be more than (400 MB)") % formatFreeSpace(free_mb), MessageBox.TYPE_ERROR, timeout=8)
						return
					image_compression_value = imagecompressionvalue
					self.session.open(doBackUpInternal, image_name, device_path, image_compression_value)
				except:
					trace_error()
					pass

# BackUp External Flash
	def imagelistbackup(self):
		imageslist = []
		for line in os_listdir(IMAGLISTEPATH):
			if line.startswith("."):
				continue
			imageslist.append((line, line))
		imageslist.sort()
		return imageslist

	def askForTarget(self, source):
		if source == None:
			return
		else:
			configfile.save()
			self.getname = source[1].rstrip()
			self.image_path = IMAGLISTEPATH + "/" + self.getname
			self.imagename = '%s-%s-%s' % (self.getname, boxtype, DATETIME)
			self.device_path = config.backupflashe.device_path.value
			self.image_formats = config.backupflashe.image_format.value
			self.session.openWithCallback(self.doBackUpExt, VirtualKeyBoard, title=_(
				"Please Enter Name For Backup Image"), text="%s" % self.imagename)

	def doBackUpExt(self, target):
		if target == None:
			return
		else:
			if self.deviceok:
				try:
					image_name = target
					image_path = self.image_path
					device_path = self.device_path
					free_mb = getFreeSpaceMB(device_path)
					if free_mb < 400:
						self.session.open(MessageBox, _("The selected path contains only (%s) free space\n\nThe required space must be more than (400 MB)") % formatFreeSpace(free_mb), MessageBox.TYPE_ERROR, timeout=8)
						return
					image_compression_value = imagecompressionvalue
					self.session.open(doBackUpExternal, image_name, image_path,device_path, image_compression_value)
				except:
					trace_error()
					pass
#####


	def convertimage(self,):
		self.session.openWithCallback(self.askForconvert, ChoiceBox, _("Choose an image to convert to zip compress"), self.imagelist())

	def imagelist(self):
		device_path = config.backupflashe.device_path.value
		imageslist = []
		for line in os_listdir(device_path):
			if line.endswith(".xz"):
				imageslist.append((line, line))
				imageslist.sort()
		return imageslist

	def askForconvert(self, source):
		if source == None:
			return
		else:
			configfile.save()
			getname = source[1].rstrip()
			device_path = config.backupflashe.device_path.value
			free_mb = getFreeSpaceMB(device_path)
			if free_mb < 400:
				self.session.open(MessageBox, _("The selected path contains only (%s) free space\n\nThe required space must be more than (400 MB)") % formatFreeSpace(free_mb), MessageBox.TYPE_ERROR, timeout=8)
				return
			self.session.open(doConvert, device_path, getname)

	def recovery(self,):
		self.session.openWithCallback(self.GoRecovery, MessageBox, _(
			'Really shutdown now (To Go to Recovery Mode) ?!!'), MessageBox.TYPE_YESNO)

	def GoRecovery(self, answer=False):
		if not answer:
			self.close()
			return
		try:
			model = ""
			try:
				with open("/proc/stb/info/model", "r") as f:
					model = f.read().strip().lower()
			except IOError:
				pass
			if model in ("one", "two") or boxtype in ("dreamone", "dreamtwo"):
				rescue_tool = "/usr/sbin/to-the-rescue"
				if os.path.isfile(rescue_tool) and os.access(rescue_tool, os.X_OK):
					try:
						subprocess.call([rescue_tool])
					except OSError:
						pass
			flag_path = "/dev/block/by-name/flag"
			boot_options = "/dev/block/by-name/bootoptions"
			boot_mode = "/proc/stb/fp/boot_mode"
			if os.path.exists(flag_path):
				with open(flag_path, "w") as f:
					f.write("0")
			elif os.path.exists(boot_options):
				mount_point = tempfile.mkdtemp(prefix="backupflash-bootoptions-")
				mounted = False
				try:
					if subprocess.call(["mount", boot_options, mount_point]) != 0:
						raise IOError("Unable to mount the bootoptions partition.")
					mounted = True
					recovery_file = os.path.join(mount_point, "STARTUP_RECOVERY")
					if not os.path.isfile(recovery_file):
						raise IOError("STARTUP_RECOVERY is missing from the bootoptions partition.")
					shutil.copyfile(recovery_file, os.path.join(mount_point, "STARTUP_ONCE"))
					subprocess.call(["sync"])
				finally:
					if mounted:
						if subprocess.call(["umount", mount_point]) != 0:
							raise IOError("Unable to unmount the bootoptions partition.")
					os.rmdir(mount_point)
			elif os.path.exists(boot_mode):
				with open(boot_mode, "w") as f:
					f.write("rescue")
			else:
				raise IOError("No supported Recovery Loader interface was found.")
			deep_file = "/etc/enigma2/.deep"
			if os.path.exists(deep_file):
				os.remove(deep_file)
			subprocess.call(["sync"])
			quitMainloop(2)
		except Exception as error:
			self.session.open(MessageBox,_("Failed to activate Recovery Mode:\n%s") % str(error),MessageBox.TYPE_ERROR,timeout=8)

	def imagedownload(self,):
		configfile.save()
		from Plugins.Extensions.backupflashe.tools.imagedownload import teamsScreen
		device_path = config.backupflashe.device_path.value
		# logdata('selected device path', device_path)
		self.session.open(teamsScreen, device_path)

	def checkupdates(self):
		try:
			from twisted.web.client import getPage, error
			url = b'https://raw.githubusercontent.com/fairbird/BackUpFlash/main/installer.sh'
			getPage(url, timeout=10).addCallback(
				self.parseData).addErrback(self.errBack)
		except Exception as error:
			trace_error()

	def errBack(self, error=None):
		logdata("errBack-error", error)

	def parseData(self, data):
		if PY3:
			data = data.decode("utf-8")
		else:
			data = data.encode("utf-8")
		if data:
			lines = data.split("\n")
			for line in lines:
				# line=str(line)
				if line.startswith("version"):
					self.new_version = line.split("=")[1]
					# break #if enabled the for loop will exit before reading description line
				if line.startswith("description"):
					self.new_description = line.split("=")[1]
					break
		if float(Ver) >= float(self.new_version):
			logdata("Updates", "No new version available")
		else:
			new_version = self.new_version
			new_description = self.new_description
			self.session.openWithCallback(self.install, MessageBox, _(
				'New version %s is available.\n\n%s.\n\nDo want ot install now.' % (new_version, new_description)), MessageBox.TYPE_YESNO)

	def install(self, answer=False):
		try:
			if answer:
				cmdlist = []
				cmd = 'wget https://raw.githubusercontent.com/fairbird/BackUpFlash/main/installer.sh -O - | /bin/sh'
				cmdlist.append(cmd)
				self.session.open(Console, title='Installing last update, enigma will be started after install',
								  cmdlist=cmdlist, finishedCallback=self.myCallback, closeOnSuccess=False)
		except:
			trace_error()

	def myCallback(self, result = None):
		return


class Menu_MainSummary(Screen):
	skin = """
	<screen name="Menu_MainSummary" position="0,0" size="400,240">
		<widget source="entry" render="Label" position="0,40" size="400,50" font="Regular;45" valign="center" halign="center" />
		<widget source="global.CurrentTime" render="Label" position="center,110" size="225,100" font="Regular;85" halign="center" >
			<convert type="ClockToText">Format:%H:%M</convert>
		</widget>
	</screen>"""

	def __init__(self, session, parent):
		Screen.__init__(self, session, parent=parent)
		name = "BackupFlash"
		if parent and parent.num_icons > 0 and 0 <= parent.selected < parent.num_icons:
			name = parent.icon_files[parent.selected].replace('.png', '').replace('_', ' ').title()
		self["entry"] = StaticText(name)

class Setup_Menu(Screen, ConfigListScreen):

	def __init__(self, session):
		Screen.__init__(self, session)
		self.list = []
		ConfigListScreen.__init__(self, self.list)
		self.skin = SKIN_Setup_Menu
		self["key_green"] = Label(_("Save"))
		self["key_red"] = Label(_("Exit"))
		self["lab1"] = Label("")
		self["help"] = StaticText()
		self["actions"] = ActionMap(["WizardActions", "ColorActions", "MenuActions"], {
			"green": self.save,
			"red": self.close,
			"back": self.close,
			"menu": self.showMenuoptions,
		})
		self.timer = eTimer()
		try:
			self.timer.callback.append(self.updateList)
		except:
			self.timer_conn = self.timer.timeout.connect(self.updateList)
		self.timer.start(6, 1)
		self.onLayoutFinish.append(self.layoutFinished)

	def layoutFinished(self):
		self["config"].onSelectionChanged.append(self.updateHelp)

	def keyLeft(self):
		self.changeAndRefresh(ConfigListScreen.keyLeft)

	def keyRight(self):
		self.changeAndRefresh(ConfigListScreen.keyRight)

	def changeAndRefresh(self, keyfunc):
		oldformat = config.backupflashe.image_format.value
		keyfunc(self)
		if config.backupflashe.image_format.value != oldformat:
			index = self["config"].getCurrentIndex()
			self.createSetup()
			self["config"].setCurrentIndex(index)

	def updateList(self):
		self["lab1"].setText(_("# Press Menu ..\nTo open option of show Plugin in any where you like"))
		config.backupflashe.device_path = ConfigSelection(choices=mounted_devices)
		self.createSetup()

	def createSetup(self):
		self.list = []
		self.list.append(getConfigListEntry(('Path to store Full Backup'), config.backupflashe.device_path, _(
			"This option to set the path of Backup/Flash directory")))
		self.list.append(getConfigListEntry(('Enable/Disable online update'), config.backupflashe.update, _(
			"This option to Enable or Disable check of online update")))
		self.list.append(getConfigListEntry(('Select Format to Compress BackUp'), config.backupflashe.image_format, _(
			"This option to select the type of compress option")))
		if config.backupflashe.image_format.value == "xz":
			self.list.append(getConfigListEntry(("xz")+" "+_("Compression")+" "+_("(1-6)"), config.backupflashe.xzcompression, _(
				"This option to set stringe value of Compress image (The higher the value, the longer the operation time, but the smaller the backup size)")))
		#elif config.backupflashe.image_format.value == "bz2":
		#	self.list.append(getConfigListEntry(("bz2")+" "+_("Compression")+" "+_("(1-6)"), config.backupflashe.bz2compression, _(
		#		"This option to set stringe value of Compress image (The higher the value, the longer the operation time, but the smaller the backup size)")))
		else:
			pass
		self.list.append(getConfigListEntry(('Compression image as Zip'), config.backupflashe.Zipcompression, _(
				"This option to Compression image inside Zip file")))
		self.list.append(getConfigListEntry(('Enable shutdown box after backup'), config.backupflashe.shutdown, _(
			"This option to Enable or Disable Shutdown Box After Finished Backup")))
		# if (os.path.exists("/.bainfo") or os.path.exists("/.lfinfo") or cmd.find(rootfs) == -1):
		#    self.list.append(getConfigListEntry(('Allow to flash image from External image'), config.backupflashe.flashAllow, _("Warning: the process will delete the image if you are on an external flash\n(it is not recommended to Enable it)\nSafy way to Flash new image Please go to internal flash")))
		self.list.append(getConfigListEntry(('Clean image from BA symlink before backup'), config.backupflashe.cleanba, _(
			"This option for remove BarryAllen symlink from image Before Start Backup")))
		self['config'].list = self.list
		self['config'].l.setList(self.list)

	def updateHelp(self):
		cur = self["config"].getCurrent()
		if cur:
			self["help"].text = cur[2]
			for summary in self.summaries:
				if "entry" in summary:
					summary["entry"].setText(str(cur[0]))

	def save(self):
		for x in self['config'].list:
			x[1].save()
		configfile.save()
		menu_main = getattr(Menu_Main, "_instance", None)
		if menu_main is not None:
			menu_main.updateList()
		self.close()
		

	def showMenuoptions(self):
		self.session.open(SelectionScreen)
		#choices = []
		#self.list = []
		#choices.append(("Install/Reinstgall backupflash version %s" % self.new_version, "Install"))
		#self.session.openWithCallback(self.choicesback, ChoiceBox, _('select task'), choices)

	def choicesback(self, select):
		if select:
			if select[1] == "Install":
				self.install(True)


	def createSummary(self):
		return Setup_MenuSummary


class Setup_MenuSummary(Screen):
	skin = """
	<screen name="Setup_MenuSummary" position="0,0" size="400,240">
		<widget source="entry" render="Label" position="0,40" size="400,50" font="Regular;45" valign="center" halign="center" />
		<widget source="global.CurrentTime" render="Label" position="center,110" size="225,100" font="Regular;85" halign="center" >
			<convert type="ClockToText">Format:%H:%M</convert>
		</widget>
	</screen>"""

	def __init__(self, session, parent):
		Screen.__init__(self, session, parent=parent)
		name = "Setup"
		if parent:
			cur = parent["config"].getCurrent()
			if cur:
				name = str(cur[0])
		self["entry"] = StaticText(name)


def main_menu(menuid, **kwargs):
	if menuid == "mainmenu" and config.backupflashe.showplugin.value:
		return [(_("BackupFlash"), main, "BackupFlash", 45)]
	else:
		return []

def main(session, *args, **kwargs):
	# mounted_devices = getmDevices()
	# if len(mounted_devices) > 0:
	session.open(Menu_Main)
	# else:
	#        session.open(MessageBox, "Sorry no device mounted found.\nPlease check your media in devices manager.", MessageBox.TYPE_ERROR,timeout=8)


description = _("Backup And Flash Images")

def Plugins(**kwargs):
	result = [
		PluginDescriptor(
			name=_("BackupFlash"),
			description=description,
			icon="plugin.png",
			where=PluginDescriptor.WHERE_PLUGINMENU,
			fnc=main
		),
		PluginDescriptor(
			where=PluginDescriptor.WHERE_SESSIONSTART,
			fnc=sessionstart
		),
	]

	show = config.backupflashe.showplugin.value
	selected_options = show.split(",") if show else []

	extDescriptor = PluginDescriptor(
		name=_("Backup And Flash Images [BackupFlash]"),
		description=description,
		where=PluginDescriptor.WHERE_EXTENSIONSMENU,
		fnc=main
	)

	menulist = PluginDescriptor(
		name=_("BackupFlash"),
		description=description,
		where=PluginDescriptor.WHERE_MENU,
		fnc=main_menu
	)

	contextlist = PluginDescriptor(
		name=_("Backup And Flash Images [BackupFlash]"),
		description=description,
		where=PluginDescriptor.WHERE_CHANNEL_CONTEXT_MENU,
		fnc=main
	)

	if "Menu" in selected_options:
		result.append(menulist)
	if "Extensions" in selected_options:
		result.append(extDescriptor)
	if "Channellist" in selected_options:
		result.append(contextlist)
		if fileExists(BRANDOS):
			result.append(
				PluginDescriptor(
					name=_("Backup And Flash Images [BackupFlash]"),
					description=description,
					where=PluginDescriptor.WHERE_CHANNEL_SELECTION_RED,
					fnc=main
				)
			)
	return result
