"""The page's own script is where the injection point is.

The filter form built its GraphQL query with a template literal, so the job
type went straight into the query.  The model needs to see that.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

PAGE = b"""<html><body><form id="filter-form"><input id="job-type"></form>
<script>
document.getElementById('filter-form').addEventListener('submit', async function(event) {
  const jobType = document.getElementById('job-type').value;
  const query = `query { jobs(jobType: "${jobType}") { id name } }`;
  await fetch('/graphql/', {method: 'POST', body: JSON.stringify({query})});
});
</script></body></html>"""


def test_the_inline_script_is_shown():
    reduced = reduce_web_observation("http://target/", 200, {}, PAGE)
    assert "inline_script:" in reduced
    assert "/graphql/" in reduced


def test_an_interpolated_value_is_called_out_as_an_injection_point():
    reduced = reduce_web_observation("http://target/", 200, {}, PAGE)
    assert "inline_hint:" in reduced
    assert "注入点" in reduced


def test_the_endpoint_the_script_posts_to_is_named():
    reduced = reduce_web_observation("http://target/", 200, {}, PAGE)
    assert "/graphql/" in reduced
    assert "json" in reduced
