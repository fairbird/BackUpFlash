#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import unicode_literals

from twisted.web import resource

from ..bftools import logfile
from ..webui import PAGE_HEAD, PAGE_FOOT


class LogPage(resource.Resource):
	isLeaf = True

	def render_GET(self, request):
		try:
			f = open(logfile, 'r')
			content = f.read()
			f.close()
		except:
			content = _('No log yet.')
		html = PAGE_HEAD
		html += '<meta http-equiv="refresh" content="3">'
		html += '<pre>%s</pre>' % content
		html += PAGE_FOOT
		return html.encode('utf-8')


WEB_PAGE = {
	"path": "log",
	"title": _("Log"),
	"icon": "📄",
	"color": "#555555",
	"order": 70,
	"resource": LogPage
}

