"""Adaptor SOAP 1.1 + WSDL untuk Catalog Service (bonus; RPS M9-10, MOD 2.3).

Adaptor ini hanya *membungkus* data milik Catalog untuk klien lama yang
berbicara SOAP (mis. sistem kasir/POS lama). Tidak ada logika bisnis baru:
operasi membaca tabel yang sama dengan API REST /catalog/v1.

Operasi (document/literal wrapped):
  GetMenu(category?)                  -> daftar MenuItem
  GetMenuItem(menuId)                 -> MenuItem
  CheckAvailability(menuId, quantity) -> stok dan ketersediaan

Keamanan: XML diurai dengan defusedxml (DTD/entitas eksternal ditolak,
mencegah XXE dan "billion laughs"), ukuran permintaan dibatasi 64 KB.
"""
from xml.sax.saxutils import escape

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring
from flask import Response, request

NS = "urn:kalola:catalog:v1"
SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
PATH = "/catalog/soap/v1"
MAX_BYTES = 64 * 1024

WSDL_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<definitions name="KalolaCatalog" targetNamespace="{ns}"
    xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/"
    xmlns:tns="{ns}" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <documentation>Kalola Coffee - Catalog Service, adaptor SOAP 1.1 (read-only). Versi v1.</documentation>
  <types>
    <xsd:schema targetNamespace="{ns}" elementFormDefault="qualified">
      <xsd:complexType name="MenuItem">
        <xsd:sequence>
          <xsd:element name="menuId" type="xsd:string"/>
          <xsd:element name="name" type="xsd:string"/>
          <xsd:element name="category" type="xsd:string"/>
          <xsd:element name="price" type="xsd:int"/>
          <xsd:element name="stock" type="xsd:int"/>
          <xsd:element name="available" type="xsd:boolean"/>
        </xsd:sequence>
      </xsd:complexType>
      <xsd:element name="GetMenu">
        <xsd:complexType><xsd:sequence>
          <xsd:element name="category" type="xsd:string" minOccurs="0"/>
        </xsd:sequence></xsd:complexType>
      </xsd:element>
      <xsd:element name="GetMenuResponse">
        <xsd:complexType><xsd:sequence>
          <xsd:element name="item" type="tns:MenuItem" minOccurs="0" maxOccurs="unbounded"/>
        </xsd:sequence></xsd:complexType>
      </xsd:element>
      <xsd:element name="GetMenuItem">
        <xsd:complexType><xsd:sequence>
          <xsd:element name="menuId" type="xsd:string"/>
        </xsd:sequence></xsd:complexType>
      </xsd:element>
      <xsd:element name="GetMenuItemResponse">
        <xsd:complexType><xsd:sequence>
          <xsd:element name="item" type="tns:MenuItem"/>
        </xsd:sequence></xsd:complexType>
      </xsd:element>
      <xsd:element name="CheckAvailability">
        <xsd:complexType><xsd:sequence>
          <xsd:element name="menuId" type="xsd:string"/>
          <xsd:element name="quantity" type="xsd:int"/>
        </xsd:sequence></xsd:complexType>
      </xsd:element>
      <xsd:element name="CheckAvailabilityResponse">
        <xsd:complexType><xsd:sequence>
          <xsd:element name="menuId" type="xsd:string"/>
          <xsd:element name="requested" type="xsd:int"/>
          <xsd:element name="stock" type="xsd:int"/>
          <xsd:element name="available" type="xsd:boolean"/>
        </xsd:sequence></xsd:complexType>
      </xsd:element>
    </xsd:schema>
  </types>
{messages}
  <portType name="CatalogPortType">
{port_ops}
  </portType>
  <binding name="CatalogBinding" type="tns:CatalogPortType">
    <soap:binding style="document" transport="http://schemas.xmlsoap.org/soap/http"/>
{binding_ops}
  </binding>
  <service name="CatalogService">
    <port name="CatalogPort" binding="tns:CatalogBinding">
      <soap:address location="{location}"/>
    </port>
  </service>
</definitions>
"""
OPERATIONS = ("GetMenu", "GetMenuItem", "CheckAvailability")


def build_wsdl(location):
    messages = "\n".join(
        f'  <message name="{op}Input"><part name="parameters" element="tns:{op}"/></message>\n'
        f'  <message name="{op}Output"><part name="parameters" element="tns:{op}Response"/></message>'
        for op in OPERATIONS)
    port_ops = "\n".join(
        f'    <operation name="{op}"><input message="tns:{op}Input"/><output message="tns:{op}Output"/></operation>'
        for op in OPERATIONS)
    binding_ops = "\n".join(
        f'    <operation name="{op}"><soap:operation soapAction="{NS}#{op}"/>'
        f'<input><soap:body use="literal"/></input><output><soap:body use="literal"/></output></operation>'
        for op in OPERATIONS)
    return WSDL_TEMPLATE.format(ns=NS, messages=messages, port_ops=port_ops, binding_ops=binding_ops,
                                location=escape(location))


def envelope(body_xml):
    return (f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<soap:Envelope xmlns:soap="{SOAP_NS}" xmlns:tns="{NS}"><soap:Body>{body_xml}</soap:Body></soap:Envelope>')


def fault(code, message, status=500):
    xml = envelope(f"<soap:Fault><faultcode>soap:{code}</faultcode>"
                   f"<faultstring>{escape(message)}</faultstring></soap:Fault>")
    return Response(xml, status=status, mimetype="text/xml")


def item_xml(tag, it):
    return (f"<tns:{tag}><tns:menuId>{escape(it['menu_id'])}</tns:menuId>"
            f"<tns:name>{escape(it['name'])}</tns:name><tns:category>{escape(it['category'])}</tns:category>"
            f"<tns:price>{it['price']}</tns:price><tns:stock>{it['stock']}</tns:stock>"
            f"<tns:available>{'true' if it['available'] else 'false'}</tns:available></tns:{tag}>")


def _text(el, name):
    child = el.find(f"{{{NS}}}{name}")
    if child is None:
        child = el.find(name)  # toleran terhadap klien yang tidak memakai namespace
    return None if child is None or child.text is None else child.text.strip()


def register_soap(app, db, item_dict, metrics):
    """Pasang GET ?wsdl dan POST SOAP pada aplikasi Catalog."""

    def find_item(menu_id):
        row = db().execute("SELECT * FROM menu_items WHERE id=?", (menu_id,)).fetchone()
        return item_dict(row) if row else None

    @app.get(PATH)
    def soap_wsdl():
        # gateway mengirim alamat publiknya agar klien memanggil lewat gateway
        base = request.headers.get("X-Public-Base-Url") or request.url_root
        location = base.rstrip("/") + (request.headers.get("X-Public-Path") or PATH)
        return Response(build_wsdl(location), mimetype="text/xml")

    @app.post(PATH)
    def soap_call():
        if request.content_length and request.content_length > MAX_BYTES:
            return fault("Client", "Permintaan melebihi 64 KB")
        try:
            root = fromstring(request.get_data(), forbid_dtd=True)
        except (ParseError, DefusedXmlException, ValueError) as exc:
            return fault("Client", f"XML tidak valid atau tidak diizinkan: {type(exc).__name__}")
        body = root.find(f"{{{SOAP_NS}}}Body")
        if body is None or len(body) == 0:
            return fault("Client", "SOAP Body tidak ditemukan")
        req = body[0]
        op = req.tag.split("}")[-1]
        metrics.inc("soap_requests_total", operation=op)

        if op == "GetMenu":
            category = _text(req, "category")
            q, args = "SELECT * FROM menu_items", []
            if category:
                q += " WHERE category=?"
                args.append(category)
            items = [item_dict(r) for r in db().execute(q + " ORDER BY id", args).fetchall()]
            xml = "<tns:GetMenuResponse>" + "".join(item_xml("item", i) for i in items) + "</tns:GetMenuResponse>"
        elif op == "GetMenuItem":
            menu_id = _text(req, "menuId")
            if not menu_id:
                return fault("Client", "menuId wajib diisi")
            it = find_item(menu_id)
            if not it:
                return fault("Client", f"MENU_NOT_FOUND: menu {menu_id} tidak ditemukan")
            xml = f"<tns:GetMenuItemResponse>{item_xml('item', it)}</tns:GetMenuItemResponse>"
        elif op == "CheckAvailability":
            menu_id, qty = _text(req, "menuId"), _text(req, "quantity")
            try:
                qty = int(qty)
            except (TypeError, ValueError):
                return fault("Client", "quantity harus bilangan bulat")
            if qty <= 0 or not menu_id:
                return fault("Client", "menuId wajib diisi dan quantity harus > 0")
            it = find_item(menu_id)
            if not it:
                return fault("Client", f"MENU_NOT_FOUND: menu {menu_id} tidak ditemukan")
            ok = it["available"] and it["stock"] >= qty
            xml = (f"<tns:CheckAvailabilityResponse><tns:menuId>{escape(menu_id)}</tns:menuId>"
                   f"<tns:requested>{qty}</tns:requested><tns:stock>{it['stock']}</tns:stock>"
                   f"<tns:available>{'true' if ok else 'false'}</tns:available></tns:CheckAvailabilityResponse>")
        else:
            return fault("Client", f"Operasi {op} tidak dikenal")
        return Response(envelope(xml), mimetype="text/xml")
