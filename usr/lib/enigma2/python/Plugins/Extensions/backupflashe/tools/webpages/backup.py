#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import unicode_literals

import os

from twisted.web import resource
from Components.config import configfile

from ..backup import doBackUpInternal, doBackUpExternal
from ..bftools import getimage_name
from ..webui import (
	PAGE_HEAD, PAGE_FOOT, boxtype, getDateTime, getConfiguredDevicePath,
	detectExternalImagesPath, getCompressionValue, getWebSession
)


class BackupPage(resource.Resource):
	isLeaf = True

	def render_GET(self, request):
		action = request.args.get(b'action', [b''])[0].decode('utf-8')
		if action == 'internal':
			return self.runInternal(request)
		if action == 'external':
			return self.runExternal(request)
		return self.showForm(request)

	def showForm(self, request):
		device = getConfiguredDevicePath()
		default_name = '%s-%s-%s' % (getimage_name(), boxtype, getDateTime())

		html = PAGE_HEAD
		if not device:
			html += '<p>%s <a href="/settings">%s</a></p>' % (_('No storage path configured.'), _('Go to Settings'))
			html += PAGE_FOOT
			return html.encode('utf-8')

		html += '<h2>%s</h2>' % _('Backup Current (Internal) Image')
		html += '<p>%s <b>%s</b></p>' % (_('Storage path:'), device)
		html += '<form action="/backup" method="get">'
		html += '<input type="hidden" name="action" value="internal">'
		html += '<label>%s</label><input type="text" name="name" value="%s">' % (_('Backup name'), default_name)
		html += '<button type="submit">%s</button>' % _('Start Internal Backup')
		html += '</form>'

		image_path = detectExternalImagesPath()
		if image_path:
			try:
				files = sorted([f for f in os.listdir(image_path) if not f.startswith('.')])
			except:
				files = []
			file_options = ''.join(['<option value="%s">%s</option>' % (f, f) for f in files])
			if not file_options:
				file_options = '<option value="">%s</option>' % _('No image found')
			html += '<h2>%s</h2>' % _('Backup External Image')
			html += '<form action="/backup" method="get">'
			html += '<input type="hidden" name="action" value="external">'
			html += '<label>%s</label><select name="source">%s</select>' % (_('Source image'), file_options)
			html += '<label>%s</label><input type="text" name="name" value="%s">' % (_('Backup name'), default_name)
			html += '<button type="submit">%s</button>' % _('Start External Backup')
			html += '</form>'

		html += PAGE_FOOT
		return html.encode('utf-8')

	def runInternal(self, request):
		name = request.args.get(b'name', [b''])[0].decode('utf-8').strip()
		device = getConfiguredDevicePath()
		html = PAGE_HEAD
		if not name or not device:
			html += '<p>%s</p>' % _('Name and storage path are required.')
		elif getWebSession() is None:
			html += '<p>%s</p>' % _('Session not ready yet, try again in a moment.')
		else:
			configfile.save()
			getWebSession().open(doBackUpInternal, name, device, getCompressionValue())
			html += '<p>%s %s</p>' % (_('Internal backup started on:'), device)
		html += '<p><a href="/log">%s</a></p>' % _('View live log')
		html += PAGE_FOOT
		return html.encode('utf-8')

	def runExternal(self, request):
		source = request.args.get(b'source', [b''])[0].decode('utf-8')
		name = request.args.get(b'name', [b''])[0].decode('utf-8').strip()
		device = getConfiguredDevicePath()
		image_path_base = detectExternalImagesPath()
		html = PAGE_HEAD
		if not source or not name or not device or not image_path_base:
			html += '<p>%s</p>' % _('Source image, name and storage path are required.')
		elif getWebSession() is None:
			html += '<p>%s</p>' % _('Session not ready yet, try again in a moment.')
		else:
			image_path = image_path_base + "/" + source
			getWebSession().open(doBackUpExternal, name, image_path, device, getCompressionValue())
			html += '<p>%s %s</p>' % (_('External backup started on:'), device)
		html += '<p><a href="/log">%s</a></p>' % _('View live log')
		html += PAGE_FOOT
		return html.encode('utf-8')


WEB_PAGE = {
	"path": "backup",
	"title": _("Backup Image"),
	"icon": "💾",
	"color": "#3d5a66",
	"order": 10,
	"resource": BackupPage
}

