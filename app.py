"""Entrypoint Flask/WSGI para Vercel."""
from flask import Flask
from cloud import application

app = Flask(__name__, static_folder=None)
app.wsgi_app = application
