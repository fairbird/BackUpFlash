#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import unicode_literals

from twisted.web import resource
from Components.config import config, configfile

from ..bftools import getmDevices
from ..webui import PAGE_HEAD, PAGE_FOOT, boxtype, ensureDevicePathConfig


class SettingsPage(resource.Resource):
	isLeaf = True

	def render_GET(self, request):
		if request.args.get(b'save', [b''])[0] == b'1':
			return self.saveSettings(request)
		return self.showForm(request)

	def showForm(self, request):
		device_path_conf = ensureDevicePathConfig()
		devices = getmDevices()
		dev_options = ''.join(['<option value="%s"%s>%s</option>' % (d[0], ' selected' if d[0] == device_path_conf.value else '', d[0]) for d in devices]) if devices else ''

		def yesno_options(current):
			return '<option value="1"%s>%s</option><option value="0"%s>%s</option>' % (
				' selected' if current else '', _('Yes'),
				' selected' if not current else '', _('No'))

		fmt_options = ''.join(['<option value="%s"%s>%s</option>' % (v, ' selected' if v == config.backupflashe.image_format.value else '', v) for v in ('xz', 'bz2')])

		max_level = 4 if boxtype == "dm520" else 6
		xz_opts = ''.join(['<option value="%s"%s>%s</option>' % (i, ' selected' if str(i) == config.backupflashe.xzcompression.value else '', i) for i in range(1, max_level + 1)])

		html = PAGE_HEAD
		html += '<h2>%s</h2>' % _('Settings')
		html += '<form action="/settings" method="get">'
		html += '<input type="hidden" name="save" value="1">'
		html += '<label>%s</label><select name="device_path">%s</select>' % (_('Path to store Full Backup'), dev_options)
		html += '<label>%s</label><select name="update">%s</select>' % (_('Enable online update'), yesno_options(config.backupflashe.update.value))
		html += '<label>%s</label><select name="image_format">%s</select>' % (_('Compression format'), fmt_options)
		html += '<label>%s</label><select name="xzcompression">%s</select>' % (_('xz compression level'), xz_opts)
		html += '<label>%s</label><select name="zipcompression">%s</select>' % (_('Compress image as Zip'), yesno_options(config.backupflashe.Zipcompression.value))
		html += '<label>%s</label><select name="shutdown">%s</select>' % (_('Shutdown box after backup'), yesno_options(config.backupflashe.shutdown.value))
		html += '<label>%s</label><select name="cleanba">%s</select>' % (_('Clean BarryAllen symlink before backup'), yesno_options(config.backupflashe.cleanba.value))
		html += '<button type="submit">%s</button>' % _('Save Settings')
		html += '</form>'
		html += PAGE_FOOT
		return html.encode('utf-8')

	def saveSettings(self, request):
		device_path_conf = ensureDevicePathConfig()

		def arg(key, default=b''):
			return request.args.get(key.encode('utf-8'), [default])[0].decode('utf-8')

		device_path = arg('device_path')
		if device_path:
			device_path_conf.value = device_path
		config.backupflashe.update.value = (arg('update') == '1')
		config.backupflashe.image_format.value = arg('image_format') or config.backupflashe.image_format.value
		config.backupflashe.xzcompression.value = arg('xzcompression') or config.backupflashe.xzcompression.value
		config.backupflashe.Zipcompression.value = (arg('zipcompression') == '1')
		config.backupflashe.shutdown.value = (arg('shutdown') == '1')
		config.backupflashe.cleanba.value = (arg('cleanba') == '1')

		device_path_conf.save()
		for entry in (config.backupflashe.update, config.backupflashe.image_format, config.backupflashe.xzcompression,
					  config.backupflashe.Zipcompression, config.backupflashe.shutdown, config.backupflashe.cleanba):
			entry.save()
		configfile.save()

		html = PAGE_HEAD
		html += '<p>%s</p>' % _('Settings saved.')
		html += PAGE_FOOT
		return html.encode('utf-8')


WEB_PAGE = {
	"path": "settings",
	"title": _("Setup"),
	"icon": "⚙️",
	"color": "#2e2e2e",
	"order": 60,
	"resource": SettingsPage
}

