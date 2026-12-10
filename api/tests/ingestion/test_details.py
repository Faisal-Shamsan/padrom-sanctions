"""Secondary identifiers parsed from list XML (ADR 0008)."""

from src.ingestion.service import _parse_eu_xml, _parse_un_xml

EU = """<?xml version="1.0" encoding="UTF-8"?>
<export xmlns="http://eu.europa.ec/fpi/fsd/export">
  <sanctionEntity logicalId="616" euReferenceNumber="EU.320.35">
    <subjectType code="person" classificationCode="P"/>
    <nameAlias wholeName="Akhter Mohmad" strong="true" nameLanguage=""/>
    <citizenship countryIso2Code="AF" countryDescription="AFGHANISTAN"/>
    <citizenship countryIso2Code="00" countryDescription="UNKNOWN"/>
    <birthdate circa="false" birthdate="1957-01-01" year="1957" monthOfYear="1"
               dayOfMonth="1" countryIso2Code="YE"/>
    <birthdate circa="true" year="1963" countryIso2Code="AF"/>
    <birthdate circa="false" yearRangeFrom="1960" yearRangeTo="1962"/>
    <birthdate circa="false" countryIso2Code="AF"/>
    <address countryIso2Code="PK" countryDescription="PAKISTAN"/>
  </sanctionEntity>
</export>"""

UN = """<?xml version="1.0" encoding="UTF-8"?>
<CONSOLIDATED_LIST>
  <INDIVIDUALS>
    <INDIVIDUAL>
      <DATAID>6908433</DATAID>
      <FIRST_NAME>AHMED</FIRST_NAME>
      <SECOND_NAME>DIRIYE</SECOND_NAME>
      <REFERENCE_NUMBER>SOi.014</REFERENCE_NUMBER>
      <NATIONALITY><VALUE>Iran (Islamic Republic of)</VALUE></NATIONALITY>
      <NATIONALITY><VALUE>Somalia</VALUE></NATIONALITY>
      <INDIVIDUAL_ADDRESS><COUNTRY>Democratic Republic of the Congo</COUNTRY>
      </INDIVIDUAL_ADDRESS>
      <INDIVIDUAL_DATE_OF_BIRTH>
        <TYPE_OF_DATE>APPROXIMATELY</TYPE_OF_DATE><YEAR>1972</YEAR>
      </INDIVIDUAL_DATE_OF_BIRTH>
      <INDIVIDUAL_DATE_OF_BIRTH>
        <TYPE_OF_DATE>EXACT</TYPE_OF_DATE><DATE>1965-12-24</DATE>
      </INDIVIDUAL_DATE_OF_BIRTH>
      <INDIVIDUAL_DATE_OF_BIRTH>
        <TYPE_OF_DATE>BETWEEN</TYPE_OF_DATE><FROM_YEAR>1959</FROM_YEAR>
        <TO_YEAR>1965</TO_YEAR>
      </INDIVIDUAL_DATE_OF_BIRTH>
      <INDIVIDUAL_DATE_OF_BIRTH>
        <TYPE_OF_DATE>APPROXIMATELY</TYPE_OF_DATE><NOTE>30-35 years old</NOTE>
      </INDIVIDUAL_DATE_OF_BIRTH>
      <INDIVIDUAL_PLACE_OF_BIRTH><COUNTRY>Narnia</COUNTRY>
      </INDIVIDUAL_PLACE_OF_BIRTH>
    </INDIVIDUAL>
  </INDIVIDUALS>
  <ENTITIES>
    <ENTITY>
      <DATAID>1</DATAID>
      <FIRST_NAME>SOME FRONT COMPANY</FIRST_NAME>
      <REFERENCE_NUMBER>QDe.001</REFERENCE_NUMBER>
      <ENTITY_ADDRESS><COUNTRY>Türkiye</COUNTRY></ENTITY_ADDRESS>
    </ENTITY>
  </ENTITIES>
</CONSOLIDATED_LIST>"""


def test_eu_reference_birth_dates_and_countries() -> None:
    (entry,) = _parse_eu_xml(EU)
    assert entry.reference_number == "EU.320.35"
    assert entry.details is not None
    assert entry.details["birth_dates"] == [
        {"date": "1957-01-01", "year": 1957, "month": 1, "year_from": None,
         "year_to": None, "circa": False},
        {"date": None, "year": 1963, "month": None, "year_from": None,
         "year_to": None, "circa": True},
        {"date": None, "year": None, "month": None, "year_from": 1960,
         "year_to": 1962, "circa": False},
    ]  # fmt: skip
    # "00" (unknown) is dropped; birth countries and addresses are "countries"
    assert entry.details["nationalities"] == ["AF"]
    assert entry.details["countries"] == ["YE", "AF", "PK"]


def test_un_reference_birth_dates_and_country_names() -> None:
    person, entity = _parse_un_xml(UN)
    assert person.reference_number == "SOi.014"
    assert person.details is not None
    dates = person.details["birth_dates"]
    assert [(d["date"], d["year"], d["circa"]) for d in dates] == [
        (None, 1972, True),
        ("1965-12-24", 1965, False),
        (None, None, False),
    ]
    assert (dates[2]["year_from"], dates[2]["year_to"]) == (1959, 1965)
    # UN-style names resolve to ISO codes; unknown ones are dropped
    assert person.details["nationalities"] == ["IR", "SO"]
    assert person.details["countries"] == ["CD"]

    assert entity.reference_number == "QDe.001"
    assert entity.details is not None
    assert entity.details["countries"] == ["TR"]
    assert entity.details["birth_dates"] == []
