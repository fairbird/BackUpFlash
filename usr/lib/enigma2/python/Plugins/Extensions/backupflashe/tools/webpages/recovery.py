#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import unicode_literals

from twisted.web import resource
from twisted.internet import reactor
from enigma import quitMainloop
from ..webui import PAGE_HEAD, PAGE_FOOT


class RecoveryPage(resource.Resource):
	isLeaf = True

	def render_GET(self, request):
		confirm = request.args.get(b'confirm', [b''])[0].decode('utf-8')
		if confirm == '1':
			return self.doReboot(request)
		html = PAGE_HEAD
		html += '<h2>%s</h2>' % _('Recovery Mode')
		html += '<p>%s</p>' % _('This will reboot the receiver into Recovery Mode now.')
		html += '<form action="/recovery" method="get">'
		html += '<input type="hidden" name="confirm" value="1">'
		html += '<button type="submit">%s</button>' % _('Reboot to Recovery Mode')
		html += '</form>'
		html += PAGE_FOOT
		return html.encode('utf-8')

	def doReboot(self, request):
		try:
			b = open("/proc/stb/fp/boot_mode", "w")
			b.write("rescue")
			b.close()
		except:
			pass
		html = PAGE_HEAD
		html += '<p>%s</p>' % _('Rebooting into Recovery Mode...')
		html += PAGE_FOOT
		reactor.callLater(1, quitMainloop, 2)
		return html.encode('utf-8')


WEB_PAGE = {
	"path": "recovery",
	"title": _("Recovery Mode"),
	"icon": "♻️",
	"color": "#2e2e2e",
	"order": 40,
	"resource": RecoveryPage
}

