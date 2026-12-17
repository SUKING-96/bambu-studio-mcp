"""Local variants must be consumable by native Expat without Python codecs."""
import ctypes
import os
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

import pytest

from bambu_mcp.projects import ProjectFiles


def make_variant(tmp_path, scope="object"):
    source = tmp_path / "source.3mf"
    xml = '''<?xml version="1.0" encoding="UTF-8"?>
<config><object id="14"><metadata key="name" value="花瓣"/>
<metadata key="wall_loops" value="2"/>
<part id="501" subtype="normal_part"><metadata key="name" value="外壳"/></part>
<part id="502" subtype="modifier_part"><metadata key="name" value="修改器"/></part>
</object></config>'''.encode("utf-8")
    members = {"Metadata/project_settings.config": json.dumps({"wall_loops": "2"}).encode(),
               "Metadata/model_settings.config": xml,
               "3D/3dmodel.model": b"untouched geometry",
               "Metadata/plate_1.png": b"untouched preview"}
    with zipfile.ZipFile(source, "w") as archive:
        for name, value in members.items():
            archive.writestr(name, value)
    project = ProjectFiles(tmp_path / "variants", {
        "wall_loops": {"definitions": [{"config_type": "coInt"}]}})
    part_id = {"object": None, "part": "501", "modifier": "502"}[scope]
    result = project.variant(source, "local.3mf", {"wall_loops": "3"},
                             scope=scope, object_id="14", part_id=part_id)
    return source, Path(result["path"]), members


@pytest.fixture
def strict_native_parse():
    dll = Path(os.environ.get("BAMBU_TEST_EXPAT_LIBRARY", ""))
    if not dll.is_absolute() or not dll.is_file():
        pytest.skip("native Expat DLL fixture is not installed")
    library = ctypes.CDLL(str(dll))
    library.XML_ParserCreate.argtypes = [ctypes.c_char_p]
    library.XML_ParserCreate.restype = ctypes.c_void_p
    library.XML_Parse.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
    library.XML_Parse.restype = ctypes.c_int
    library.XML_GetErrorCode.argtypes = [ctypes.c_void_p]
    library.XML_GetErrorCode.restype = ctypes.c_int
    library.XML_ParserFree.argtypes = [ctypes.c_void_p]
    library.XML_ParserFree.restype = None

    def parse(data):
        # Deliberately no XML_SetUnknownEncodingHandler/Python codec fallback.
        parser = library.XML_ParserCreate(None)
        assert parser
        try:
            return library.XML_Parse(parser, data, len(data), 1), library.XML_GetErrorCode(parser)
        finally:
            library.XML_ParserFree(parser)
    return parse


@pytest.mark.parametrize("scope", ["object", "part", "modifier"])
def test_local_variant_uses_canonical_utf8_declaration(scope, tmp_path):
    _, target, _ = make_variant(tmp_path, scope)
    with zipfile.ZipFile(target) as archive:
        data = archive.read("Metadata/model_settings.config")
    encoding = data.split(b"?>", 1)[0].split(b"encoding=", 1)[1].strip(b"'\"")
    assert encoding.lower() == b"utf-8"


@pytest.mark.parametrize("scope", ["object", "part", "modifier"])
def test_native_expat_accepts_local_variant_without_unknown_encoding_handler(scope, tmp_path, strict_native_parse):
    _, target, _ = make_variant(tmp_path, scope)
    with zipfile.ZipFile(target) as archive:
        status, error = strict_native_parse(archive.read("Metadata/model_settings.config"))
    assert (status, error) == (1, 0)


def test_native_expat_fixture_reproduces_alias_failure(strict_native_parse):
    # Characterize the observed native-library assumption that Python expat hides.
    assert strict_native_parse(b"<?xml version='1.0' encoding='utf8'?><config/>") == (0, 18)
    assert strict_native_parse(b"<?xml version='1.0' encoding='UTF-8'?><config/>") == (1, 0)


def test_local_variant_preserves_unicode_geometry_and_unrelated_members(tmp_path):
    source, target, members = make_variant(tmp_path)
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
        assert archive.namelist() == list(members)
        for name in members:
            if name != "Metadata/model_settings.config":
                assert archive.read(name) == members[name]
        xml = ET.fromstring(archive.read("Metadata/model_settings.config"))
        obj = xml.find("object")
        assert obj.find("metadata[@key='name']").get("value") == "花瓣"
        assert obj.find("metadata[@key='wall_loops']").get("value") == "3"
        assert obj.find("part[@id='501']/metadata[@key='name']").get("value") == "外壳"
    with zipfile.ZipFile(source) as archive:
        assert {name: archive.read(name) for name in archive.namelist()} == members
