"""Role-aware launcher must agree with every destination's own ACL."""
from test_foundation import app, database, login, token  # noqa:F401
import re
from workspace import SECTIONS


def test_workspace_all_roles_destinations_and_private_cache():
    assert app.test_client().get('/workspace').status_code==302
    for role in ('admin','manager','cashier','kitchen','waiter','warehouse'):
        client,_=login(role)
        page=client.get('/workspace')
        assert page.status_code==200 and page.headers['Cache-Control']=='no-store'
        rendered=set(re.findall(r'class="work-card" href="([^"]+)"',page.get_data(as_text=True)))
        expected={url for _,_,links in SECTIONS for url,_,_,roles in links if role in roles}
        assert rendered==expected and '/personnel' in rendered
        for url in rendered:
            result=client.get(url)
            assert result.status_code==200,(role,url,result.status_code)
        for sensitive in ('/suppliers','/supplier-settlements','/losses','/planning','/costs'):
            if role not in ('manager','admin'):
                assert sensitive not in rendered and client.get(sensitive).status_code==403
