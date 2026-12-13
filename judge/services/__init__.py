"""Domain actions shared by the web views and the API.

Functions here take validated forms or plain data plus the acting user, and never a request or a response, so any
front end (Django views, `judge.views.api`, a future backend) can call them and get the same side effects.
"""
