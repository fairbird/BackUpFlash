#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import unicode_literals

import os

from twisted.web import resource

from ..convert import doConvert
from ..webui import PAGE_HEAD, PAGE_FOOT, getConfiguredDevicePath, getWebSession


class ConvertPage(resource.Resource):
	isLeaf = True

	def render_GET(self, request):
		run_name = request.args.get(b'run', [b''])[0].decode('utf-8')
		if run_name:
			return self.runConvert(request, run_name)
		return self.showFiles(request)

	def showFiles(self, request):
		device = getConfiguredDevicePath()
		html = PAGE_HEAD
		if not device:
			html += '<p>%s <a href="/settings">%s</a></p>' % (_('No storage path configured.'), _('Go to Settings'))
			html += PAGE_FOOT
			return html.encode('utf-8')
		try:
			files = sorted([f for f in os.listdir(device) if f.endswith('.xz')])
		except:
			files = []
		html += '<h2>%s: %s</h2>' % (_('Images on'), device)
		if not files:
			html += '<p>%s</p>' % _('No .xz images found on this device.')
		for f in files:
			html += '<div class="item"><span>%s</span><a href="/convert?run=%s">%s</a></div>' % (f, f, _('Convert'))
		html += PAGE_FOOT
		return html.encode('utf-8')

	def runConvert(self, request, name):
		device = getConfiguredDevicePath()
		html = PAGE_HEAD
		if getWebSession() is None:
			html += '<p>%s</p>' % _('Session not ready yet, try again in a moment.')
		else:
			getWebSession().open(doConvert, device, name)
			html += '<p>%s %s</p>' % (_('Convert started for:'), name)
		html += '<p><a href="/log">%s</a></p>' % _('View live log')
		html += PAGE_FOOT
		return html.encode('utf-8')


WEB_PAGE = {
	"path": "convert",
	"title": _("Convert Image"),
	"icon": "🔄",
	"color": "#2e2e2e",
	"order": 30,
	"resource": ConvertPage
}

