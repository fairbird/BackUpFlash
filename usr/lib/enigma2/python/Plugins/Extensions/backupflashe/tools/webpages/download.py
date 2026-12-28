#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import unicode_literals

import os

from twisted.web import resource

try:
	from urllib.parse import quote
except ImportError:
	from urllib import quote

from ..imagedownload import teamsScreen, imagesScreen
from ..download import imagedownloadScreen
from ..webui import PAGE_HEAD, PAGE_FOOT, boxtype, getConfiguredDevicePath, getWebSession


def getCategoryList():
	cats = []
	if boxtype in ("dreamone", "dreamtwo"):
		cats.append(('aio', 'DreamOS AIO Images'))
	cats.append(('dreamos', 'DreamOS OE2.5 Images'))
	cats.append(('opensource', 'Open Source OE2.0 Images'))
	cats.append(('neutrino', 'Neutrino Images'))
	return cats


def fetchTeamsList(category):
	method_map = {'aio': 'AIO', 'dreamos': 'DreamOS', 'opensource': 'opensource', 'neutrino': 'neutrino'}
	methodname = method_map.get(category)
	if not methodname:
		return []
	helper = teamsScreen.__new__(teamsScreen)
	try:
		return getattr(helper, methodname)()
	except:
		return []


def fetchTeamImages(teamKey):
	helper = imagesScreen.__new__(imagesScreen)
	helper.teamName = teamKey
	try:
		return helper.getteam_images()
	except:
		return []


class DownloadPage(resource.Resource):
	isLeaf = True

	def render_GET(self, request):
		def arg(key):
			return request.args.get(key.encode('utf-8'), [b''])[0].decode('utf-8')

		category = arg('category')
		team = arg('team')
		name = arg('name')
		link = arg('link')
		run = arg('run')

		if name and link and run == '1':
			return self.runDownload(name, link)
		if name and link:
			return self.showConfirm(name, link)
		if category and team:
			return self.showImages(category, team)
		if category:
			return self.showTeams(category)
		return self.showCategories()

	def showCategories(self):
		html = PAGE_HEAD
		html += '<h2>%s</h2>' % _('Select image category')
		for key, label in getCategoryList():
			html += '<div class="item"><span>%s</span><a href="/download?category=%s">%s</a></div>' % (label, key, _('Open'))
		html += PAGE_FOOT
		return html.encode('utf-8')

	def showTeams(self, category):
		teams = fetchTeamsList(category)
		html = PAGE_HEAD
		html += '<h2>%s</h2>' % _('Select team')
		if not teams:
			html += '<p>%s</p>' % _('No teams available for this category on your device.')
		for tname, tkey in teams:
			html += '<div class="item"><span>%s</span><a href="/download?category=%s&team=%s">%s</a></div>' % (tname, category, quote(tkey), _('Open'))
		html += '<p><a href="/download">%s</a></p>' % _('Back to categories')
		html += PAGE_FOOT
		return html.encode('utf-8')

	def showImages(self, category, team):
		images = fetchTeamImages(team)
		html = PAGE_HEAD
		html += '<h2>%s: %s</h2>' % (_('Images for'), team)
		if not images:
			html += '<p>%s</p>' % _('Unable to get images, internet down or server unresponsive.')
		for item in images:
			iname, ilink = item[0], item[1]
			html += '<div class="item"><span>%s</span><a href="/download?category=%s&team=%s&name=%s&link=%s">%s</a></div>' % (
				iname, category, quote(team), quote(iname), quote(ilink, safe=''), _('Select'))
		html += '<p><a href="/download?category=%s">%s</a></p>' % (category, _('Back to teams'))
		html += PAGE_FOOT
		return html.encode('utf-8')

	def showConfirm(self, name, link):
		device = getConfiguredDevicePath()
		html = PAGE_HEAD
		if not device:
			html += '<p>%s <a href="/settings">%s</a></p>' % (_('No storage path configured.'), _('Go to Settings'))
			html += PAGE_FOOT
			return html.encode('utf-8')
		html += '<h2>%s: %s</h2>' % (_('Download'), name)
		html += '<p>%s <b>%s</b></p>' % (_('Save to:'), device)
		html += '<form action="/download" method="get">'
		html += '<input type="hidden" name="name" value="%s">' % name
		html += '<input type="hidden" name="link" value="%s">' % link
		html += '<input type="hidden" name="run" value="1">'
		html += '<button type="submit">%s</button>' % _('Start Download')
		html += '</form>'
		html += PAGE_FOOT
		return html.encode('utf-8')

	def runDownload(self, name, link):
		device = getConfiguredDevicePath()
		html = PAGE_HEAD
		if not device:
			html += '<p>%s</p>' % _('No storage path configured.')
		elif getWebSession() is None:
			html += '<p>%s</p>' % _('Session not ready yet, try again in a moment.')
		else:
			imagePath = os.path.join(device, name)
			getWebSession().open(imagedownloadScreen, name, link, imagePath, True)
			html += '<p>%s %s</p>' % (_('Download started:'), name)
		html += '<p><a href="/log">%s</a></p>' % _('View live log')
		html += PAGE_FOOT
		return html.encode('utf-8')


WEB_PAGE = {
	"path": "download",
	"title": _("Download Image"),
	"icon": "⬇️",
	"color": "#1596c7",
	"order": 50,
	"resource": DownloadPage
}
