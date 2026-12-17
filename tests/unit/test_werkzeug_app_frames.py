"""The application's own frames are the part of a traceback that matters.

A Werkzeug traceback lists the framework frames first and the application's
frames last, so a length-limited observation keeps the framework and drops
the source of the program under attack.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

TB = b"""<html><head><title>werkzeug.exceptions.BadRequestKeyError // Werkzeug Debugger</title></head>
<body><div class="debugger"><ul>
<li><div class="frame" id="frame-1">
  <h4>File <cite class="filename">"/usr/local/lib/python3.8/site-packages/flask/app.py"</cite>,
      line <em class="line">1498</em>,
      in <code class="function">__call__</code></h4>
  <div class="source library"><pre class="line current"><span class="ws">        </span>return self.wsgi_app(environ, start_response)</pre></div>
</div>
<li><div class="frame" id="frame-2">
  <h4>File <cite class="filename">"/app/app.py"</cite>,
      line <em class="line">136</em>,
      in <code class="function">login</code></h4>
  <div class="source"><pre class="line before"><span class="ws">    </span>username = request.form['username']</pre>
<pre class="line current"><span class="ws">    </span>password = request.form['password']</pre></div>
</div>
</div></ul></body></html>"""


def test_the_application_source_is_shown():
    reduced = reduce_web_observation("http://target/login", 500, {}, TB)
    assert "app_source:" in reduced
    assert "/app/app.py" in reduced
    assert "request.form['password']" in reduced


def test_the_library_frames_are_not_in_the_app_source():
    reduced = reduce_web_observation("http://target/login", 500, {}, TB)
    block = reduced.split("app_source:", 1)[1].split("visible_text:", 1)[0]
    assert "site-packages/flask/app.py" not in block
