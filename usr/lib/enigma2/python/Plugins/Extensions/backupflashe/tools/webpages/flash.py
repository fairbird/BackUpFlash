#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import unicode_literals

import json

from twisted.web import resource

from ..webflash import (
	listFlashImages, startFlashPreflight, confirmFlash, cancelFlash,
	getFlashStatus, getActiveFlashToken
)
from ..webui import PAGE_HEAD, PAGE_FOOT, getConfiguredDevicePath


def _arg(request, name):
	values = request.args.get(name.encode("utf-8"), [b""])
	value = values[0]
	if not isinstance(value, str):
		value = value.decode("utf-8", "replace")
	return value


try:
	text_type = unicode
except NameError:
	text_type = str


def _escape(value):
	if not isinstance(value, text_type):
		value = value.decode("utf-8", "replace") if isinstance(value, bytes) else text_type(value)
	return (value.replace("&", "&amp;")
                 .replace("<", "&lt;")
                 .replace(">", "&gt;")
                 .replace('"', "&quot;")
                 .replace("'", "&#39;"))


class FlashPage(resource.Resource):
	isLeaf = True

	def render_GET(self, request):
		token = _arg(request, "status")
		if token:
			request.setHeader("content-type", "application/json; charset=utf-8")
			request.setHeader("cache-control", "no-store, no-cache, must-revalidate")
			return json.dumps(getFlashStatus(token)).encode("utf-8")
		token = getActiveFlashToken()
		if token:
			return self.showStatus(token)
		return self.showForm()

	def render_POST(self, request):
		action = _arg(request, "action")
		token = _arg(request, "token")
		try:
			if action == "start":
				token = startFlashPreflight(getConfiguredDevicePath(), _arg(request, "image"))
			elif action == "write":
				confirmFlash(token, _arg(request, "confirmation"))
			elif action == "cancel":
				cancelFlash(token)
				return self.showForm(message="The flash operation was cancelled. No flash data was written.")
			else:
				raise ValueError("Unknown Flash Image action.")
			return self.showStatus(token)
		except Exception as error:
			if token:
				return self.showStatus(token)
			return self.showForm(message=str(error), error=True)

	def showForm(self, message=None, error=False):
		device = getConfiguredDevicePath()
		html = PAGE_HEAD
		html += '<h2>%s</h2>' % _('Flash Internal Image')
		if message:
			color = "#ff8a80" if error else "#9be7a5"
			html += '<p style="color:%s">%s</p>' % (color, _escape(message))
		if not device:
			html += '<p>%s <a href="/settings">%s</a></p>' % (
				_('No storage path configured.'), _('Go to Settings')
			)
		else:
			try:
				images = listFlashImages(device)
			except Exception as error:
				images = []
				html += '<p style="color:#ff8a80">%s</p>' % _escape(error)
			html += '<p>%s <b>%s</b></p>' % (_('Image directory:'), _escape(device))
			if images:
				options = ''.join(
					'<option value="%s">%s</option>' % (_escape(name), _escape(name))
					for name, path in images
				)
				html += '<form action="/flash" method="post">'
				html += '<input type="hidden" name="action" value="start">'
				html += '<label>%s</label><select name="image" required>%s</select>' % (
					_('Select image to flash'), options
				)
				html += '<p style="color:#ffcc80">%s</p>' % _(
					'The selected image will replace the internal flash image. '
					'The first stage only checks the image and flash targets. No data is written until you confirm the second stage.'
				)
				html += '<button type="submit">%s</button>' % _('Validate Selected Image')
				html += '</form>'
			else:
				html += '<p>%s</p>' % _(
					'No matching .xz, .bz2 or .zip image was found for this receiver in the configured directory.'
				)
		html += PAGE_FOOT
		return html.encode("utf-8")

	def showStatus(self, token):
		token = _escape(token)
		html = PAGE_HEAD
		html += '<h2>%s</h2>' % _('Flash Internal Image')
		html += '<p>%s</p>' % _('Selected image:')
		html += '<p id="image-name"></p>'
		html += '<p id="flash-state">%s</p>' % _('Preparing flash operation...')
		html += '<div id="flash-controls"></div>'
		html += '<h2>%s</h2><pre id="flash-log">%s</pre>' % (
			_('Flash validation and operation log'), _('Waiting for worker output...')
		)
		html += '<p><a href="/flash">%s</a></p>' % _('Back to image selection')
		html += '<script type="text/javascript">'
		html += 'var flashToken="%s";' % token
		html += 'function pollFlashStatus(){'
		html += 'var xhr=new XMLHttpRequest();'
		html += 'xhr.open("GET","/flash?status="+flashToken+"&t="+(new Date().getTime()),true);'
		html += 'xhr.onreadystatechange=function(){if(xhr.readyState!==4)return;'
		html += 'if(xhr.status!==200){document.getElementById("flash-state").textContent="Connection interrupted. The receiver may be restarting.";return;}'
		html += 'var data;try{data=JSON.parse(xhr.responseText);}catch(e){return;}'
		html += 'document.getElementById("image-name").textContent=data.image_name||"";'
		html += 'document.getElementById("flash-state").textContent=data.message||data.state;'
		html += 'document.getElementById("flash-log").textContent=data.log||"";'
		html += 'var controls=document.getElementById("flash-controls");'
		html += 'if(data.state==="ready"){'
		html += "controls.innerHTML='<form method=\"post\" action=\"/flash\"><input type=\"hidden\" name=\"action\" value=\"write\"><input type=\"hidden\" name=\"token\" value=\"'+flashToken+'\"><p style=\"color:#ff8a80\">The preflight passed and no data has been written. Confirm only after checking the selected image and target details.</p><label>Type FLASH to confirm internal flash:</label><input type=\"text\" name=\"confirmation\" required autocomplete=\"off\"><button type=\"submit\">Start Internal Flash</button></form><form method=\"post\" action=\"/flash\"><input type=\"hidden\" name=\"action\" value=\"cancel\"><input type=\"hidden\" name=\"token\" value=\"'+flashToken+'\"><button type=\"submit\">Cancel</button></form>';"
		html += '}else if(data.state==="checking"||data.state==="preparing"||data.state==="flashing"||data.state==="started"){'
		html += 'setTimeout(pollFlashStatus,data.state==="started"?2500:1500);'
		html += '}else{controls.innerHTML="";}'
		html += '};xhr.send(null);}'
		html += 'pollFlashStatus();'
		html += '</script>'
		html += PAGE_FOOT
		return html.encode("utf-8")


WEB_PAGE = {
	"path": "flash",
	"title": _("Flash Image"),
	"icon": "⚡",
	"color": "#8e44ad",
	"order": 20,
	"resource": FlashPage
}
