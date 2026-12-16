"""Tes adaptor SOAP/WSDL Catalog, termasuk dengan klien SOAP standar (zeep)."""
import pytest

from app import create_app

H = {"X-Internal-Token": "t"}
PATH = "/catalog/soap/v1"


@pytest.fixture
def client(tmp_path):
    return create_app({"DB_PATH": str(tmp_path / "c.db"), "INTERNAL_TOKEN": "t"}).test_client()


def call(client, body):
    env = ('<?xml version="1.0"?><soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" '
           f'xmlns:k="urn:kalola:catalog:v1"><soap:Body>{body}</soap:Body></soap:Envelope>')
    return client.post(PATH, data=env, headers={**H, "Content-Type": "text/xml"})


def test_wsdl_is_served_and_lists_operations(client):
    r = client.get(PATH + "?wsdl", headers=H)
    xml = r.get_data(as_text=True)
    assert r.status_code == 200 and r.mimetype == "text/xml"
    for op in ("GetMenu", "GetMenuItem", "CheckAvailability"):
        assert f'operation name="{op}"' in xml
    assert 'soap:address location="http://localhost/catalog/soap/v1"' in xml


def test_wsdl_location_follows_gateway(client):
    r = client.get(PATH, headers={**H, "X-Public-Base-Url": "http://kalola.test:8080/",
                                  "X-Public-Path": "/soap/catalog/v1"})
    assert 'location="http://kalola.test:8080/soap/catalog/v1"' in r.get_data(as_text=True)


def test_requires_internal_token(client):
    assert client.get(PATH).status_code == 401


def test_get_menu_item_and_faults(client):
    r = call(client, "<k:GetMenuItem><k:menuId>M-001</k:menuId></k:GetMenuItem>")
    assert r.status_code == 200 and "<tns:name>Iced Creamy Milk Macchiato</tns:name>" in r.get_data(as_text=True)
    r = call(client, "<k:GetMenuItem><k:menuId>M-999</k:menuId></k:GetMenuItem>")
    assert r.status_code == 500 and "MENU_NOT_FOUND" in r.get_data(as_text=True)
    r = call(client, "<k:Hapus/>")
    assert "tidak dikenal" in r.get_data(as_text=True)
    r = call(client, "<k:CheckAvailability><k:menuId>M-001</k:menuId><k:quantity>x</k:quantity></k:CheckAvailability>")
    assert "bilangan bulat" in r.get_data(as_text=True)
    assert "Body tidak ditemukan" in client.post(
        PATH, data='<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"/>',
        headers=H).get_data(as_text=True)


def test_rejects_xxe_and_malformed_xml(client):
    xxe = ('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
           '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
           '<GetMenuItem xmlns="urn:kalola:catalog:v1"><menuId>&x;</menuId></GetMenuItem>'
           '</soap:Body></soap:Envelope>')
    r = client.post(PATH, data=xxe, headers=H)
    assert r.status_code == 500 and "tidak diizinkan" in r.get_data(as_text=True)
    assert "root:" not in r.get_data(as_text=True)
    r = client.post(PATH, data="<bukan-xml", headers=H)
    assert "XML tidak valid" in r.get_data(as_text=True)


def test_standard_soap_client_zeep(client):
    """Klien SOAP standar membaca WSDL lalu memanggil ketiga operasi."""
    zeep = pytest.importorskip("zeep")
    from zeep.transports import Transport

    class FlaskTransport(Transport):
        def load(self, url):
            return client.get(PATH, headers=H).data

        def post(self, address, message, headers):
            r = client.post(PATH, data=message, headers={**headers, **H})

            class Resp:
                status_code, content, headers = r.status_code, r.data, dict(r.headers)
                encoding = "utf-8"
            return Resp()

    soap = zeep.Client("http://localhost/catalog/soap/v1?wsdl", transport=FlaskTransport())
    items = soap.service.GetMenu(category="Tea Series")
    assert [i.name for i in items] == ["Peach Tea", "Lemon Tea", "Lychee Tea", "Strawberry Tea"]
    assert len(soap.service.GetMenu()) == 28
    one = soap.service.GetMenuItem(menuId="M-014")
    assert one.name == "Spicy Gyu-don" and one.price == 40000
    ok = soap.service.CheckAvailability(menuId="M-015", quantity=5)
    assert ok.available is True and ok.stock == 15
    assert soap.service.CheckAvailability(menuId="M-015", quantity=99).available is False
    with pytest.raises(zeep.exceptions.Fault, match="MENU_NOT_FOUND"):
        soap.service.GetMenuItem(menuId="M-404")
