#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import unicode_literals

from twisted.web import resource

from ..webui import PAGE_HEAD, PAGE_FOOT, getWebPages


class HomePage(resource.Resource):
	isLeaf = True

	def render_GET(self, request):
		html = PAGE_HEAD
		html += '<div class="grid">'
		for page in getWebPages():
			if not page.get("home", True) or not page.get("enabled", True):
				continue
			href = "/" + page["path"]
			icon = page.get("icon", "")
			label = page.get("title", page["path"])
			color = page.get("color", "#2e2e2e")
			html += '<a class="tile" href="%s"><div class="icon" style="background:%s">%s</div><div class="label">%s</div></a>' % (href, color, icon, label)
		html += '</div>'
		html += PAGE_FOOT
		return html.encode('utf-8')


WEB_PAGE = {
	"path": "",
	"title": _("Home"),
	"icon": "🏠",
	"color": "#34495e",
	"home": False,
	"order": 0,
	"resource": HomePage
}

