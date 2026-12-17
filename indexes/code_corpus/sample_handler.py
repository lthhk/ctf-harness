"""Sample source for code-graph demo (entry-driven local subgraph)."""
def route_request(req):
    return handle_request(req)


def handle_request(req):
    return query_database(req.user)


def query_database(user):
    return f"row:{user}"
