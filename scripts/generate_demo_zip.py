"""
Generate a comprehensive demo ZIP for InformaticaProjectAnalysis.

Covers all use cases:
  SIMPLE  (3 mappings) — SQ → EXP → TGT (groups together to show dedup value)
  MEDIUM  (3 mappings) — lookup join, aggregation, routing
  HIGH    (4 mappings) — SCD2 ×2 (groups together), multi-source join, complex SQL

Also generates workflow XMLs for each mapping.

Output: app/frontend/demo/acme_dw_demo.zip
"""

import html
import textwrap
import zipfile
from pathlib import Path


def xe(s: str) -> str:
    """XML-escape a string for use in attribute values."""
    return html.escape(s, quote=True)

OUT_DIR = Path(__file__).resolve().parents[1] / "app" / "frontend" / "demo"
OUT_DIR.mkdir(parents=True, exist_ok=True)
ZIP_PATH = OUT_DIR / "acme_dw_demo.zip"

# ---------------------------------------------------------------------------
# XML header shared by all files
# ---------------------------------------------------------------------------

HEADER = '<?xml version="1.0" encoding="UTF-8"?>'
REPO_OPEN = textwrap.dedent("""\
    <POWERMART CREATION_DATE="01/01/2024 00:00:00" REPOSITORY_VERSION="187.91">
      <REPOSITORY CODEPAGE="UTF-8" DATABASETYPE="Oracle" NAME="DEV_REPO" VERSION="187">
        <FOLDER DESCRIPTION="ACME DW demo estate" GROUP="" NAME="ACME_DW"
                OWNER="admin" PERMISSIONS="rwx---r--" SHARED="NOTSHARED"
                UUID="a1b2c3d4-demo-0000-0000-000000000000">
""")
REPO_CLOSE = "        </FOLDER>\n  </REPOSITORY>\n</POWERMART>\n"


def wrap(content: str) -> str:
    return HEADER + "\n" + REPO_OPEN + content + REPO_CLOSE


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def src_field(name, dtype="varchar2", precision=100, scale=0,
              nullable="YES", key_type="NOT A KEY"):
    return (f'          <SOURCEFIELD BUSINESSNAME="" DATATYPE="{dtype}" DESCRIPTION="" '
            f'FIELDNUMBER="1" FIELDPROPERTY="0" FIELDTYPE="SOURCE" HIDDEN="NO" '
            f'KEYTYPE="{key_type}" LENGTH="0" LEVEL="0" NAME="{name}" '
            f'NULLABLE="{nullable}" PHYSICALLENGTH="0" PHYSICALOFFSET="0" '
            f'PICTURETEXT="" PRECISION="{precision}" SCALE="{scale}" USAGE_FLAGS=""/>\n')


def tgt_field(name, dtype="varchar2", precision=100, scale=0,
              nullable="YES", key_type="NOT A KEY"):
    return (f'          <TARGETFIELD BUSINESSNAME="" DATATYPE="{dtype}" DESCRIPTION="" '
            f'FIELDNUMBER="1" KEYSEQUENCE="1" KEYTYPE="{key_type}" NAME="{name}" '
            f'NULLABLE="{nullable}" PICTURETEXT="" PRECISION="{precision}" SCALE="{scale}"/>\n')


def source(name, db="Oracle", fields_xml=""):
    return (f'        <SOURCE BUSINESSNAME="" DATABASETYPE="{db}" DBDNAME="ACME" '
            f'DESCRIPTION="" NAME="{name}" OBJECTVERSION="1" OWNER="ACME" '
            f'READONLY="NO" VERSIONNUMBER="1">\n'
            + fields_xml +
            '        </SOURCE>\n')


def target(name, db="Oracle", fields_xml=""):
    return (f'        <TARGET BUSINESSNAME="" CONSTRAINT="" DATABASETYPE="{db}" '
            f'DBDNAME="ACME_DW" DESCRIPTION="" NAME="{name}" OBJECTVERSION="1" '
            f'OWNER="ACME_DW" TABLEOPTIONS="" VERSIONNUMBER="1">\n'
            + fields_xml +
            '        </TARGET>\n')


def sq(name, src_name, ports_xml, sql="", src_filter=""):
    attrs = (f'          <TABLEATTRIBUTE NAME="Sql Query" VALUE="{xe(sql)}"/>\n'
             f'          <TABLEATTRIBUTE NAME="Source Filter" VALUE="{xe(src_filter)}"/>\n'
             f'          <TABLEATTRIBUTE NAME="Number Of Sorted Ports" VALUE="0"/>\n'
             f'          <TABLEATTRIBUTE NAME="Tracing Level" VALUE="Normal"/>\n'
             f'          <TABLEATTRIBUTE NAME="Select Distinct" VALUE="NO"/>\n'
             f'          <TABLEATTRIBUTE NAME="Is Partitionable" VALUE="NO"/>\n'
             f'          <TABLEATTRIBUTE NAME="Pre SQL" VALUE=""/>\n'
             f'          <TABLEATTRIBUTE NAME="Post SQL" VALUE=""/>\n')
    return (f'        <TRANSFORMATION DESCRIPTION="Source qualifier for {src_name}" '
            f'ISREUSEDINMULTIPLEMAPPINGS="NO" NAME="{name}" OBJECTVERSION="1" '
            f'REUSABLE="NO" TYPE="Source Qualifier" VERSIONNUMBER="1">\n'
            + ports_xml + attrs +
            '        </TRANSFORMATION>\n')


def exp(name, ports_xml, description="Expression transformation"):
    return (f'        <TRANSFORMATION DESCRIPTION="{description}" '
            f'ISREUSEDINMULTIPLEMAPPINGS="NO" NAME="{name}" OBJECTVERSION="1" '
            f'REUSABLE="NO" TYPE="Expression" VERSIONNUMBER="1">\n'
            + ports_xml +
            '        </TRANSFORMATION>\n')


def lkp(name, lkp_table, ports_xml, condition=""):
    attrs = (f'          <TABLEATTRIBUTE NAME="Lookup Table Name" VALUE="{xe(lkp_table)}"/>\n'
             f'          <TABLEATTRIBUTE NAME="Lookup Condition" VALUE="{xe(condition)}"/>\n'
             f'          <TABLEATTRIBUTE NAME="Lookup Cache Persistent" VALUE="NO"/>\n'
             f'          <TABLEATTRIBUTE NAME="Dynamic Lookup Cache" VALUE="NO"/>\n'
             f'          <TABLEATTRIBUTE NAME="Tracing Level" VALUE="Normal"/>\n')
    return (f'        <TRANSFORMATION DESCRIPTION="Lookup on {lkp_table}" '
            f'ISREUSEDINMULTIPLEMAPPINGS="NO" NAME="{name}" OBJECTVERSION="1" '
            f'REUSABLE="NO" TYPE="Lookup Procedure" VERSIONNUMBER="1">\n'
            + ports_xml + attrs +
            '        </TRANSFORMATION>\n')


def agg(name, ports_xml):
    attrs = ('          <TABLEATTRIBUTE NAME="Tracing Level" VALUE="Normal"/>\n'
             '          <TABLEATTRIBUTE NAME="Cache Directory" VALUE="$PMCacheDir"/>\n'
             '          <TABLEATTRIBUTE NAME="Cache Size" VALUE="Auto"/>\n'
             '          <TABLEATTRIBUTE NAME="Sorted Input" VALUE="NO"/>\n')
    return (f'        <TRANSFORMATION DESCRIPTION="Aggregator" '
            f'ISREUSEDINMULTIPLEMAPPINGS="NO" NAME="{name}" OBJECTVERSION="1" '
            f'REUSABLE="NO" TYPE="Aggregator" VERSIONNUMBER="1">\n'
            + ports_xml + attrs +
            '        </TRANSFORMATION>\n')


def router(name, ports_xml, groups_xml):
    attrs = '          <TABLEATTRIBUTE NAME="Tracing Level" VALUE="Normal"/>\n'
    return (f'        <TRANSFORMATION DESCRIPTION="Router — conditional branching" '
            f'ISREUSEDINMULTIPLEMAPPINGS="NO" NAME="{name}" OBJECTVERSION="1" '
            f'REUSABLE="NO" TYPE="Router" VERSIONNUMBER="1">\n'
            + ports_xml + groups_xml + attrs +
            '        </TRANSFORMATION>\n')


def upd_strategy(name, ports_xml, strategy_expr="IIF(DD_INSERT,0,IIF(DD_UPDATE,1,IIF(DD_DELETE,2,3)))"):
    attrs = (f'          <TABLEATTRIBUTE NAME="Update Strategy Expression" VALUE="{xe(strategy_expr)}"/>\n'
             f'          <TABLEATTRIBUTE NAME="Forward Rejected Rows" VALUE="YES"/>\n'
             f'          <TABLEATTRIBUTE NAME="Tracing Level" VALUE="Normal"/>\n')
    return (f'        <TRANSFORMATION DESCRIPTION="SCD2 update strategy" '
            f'ISREUSEDINMULTIPLEMAPPINGS="NO" NAME="{name}" OBJECTVERSION="1" '
            f'REUSABLE="NO" TYPE="Update Strategy" VERSIONNUMBER="1">\n'
            + ports_xml + attrs +
            '        </TRANSFORMATION>\n')


def seq_gen(name):
    ports = ('          <TRANSFORMFIELD DATATYPE="bigint" DEFAULTVALUE="" DESCRIPTION="" '
             'EXPRESSION="" EXPRESSIONTYPE="GENERAL" NAME="NEXTVAL" PICTURETEXT="" '
             'PORTTYPE="OUTPUT" PRECISION="10" SCALE="0"/>\n'
             '          <TRANSFORMFIELD DATATYPE="bigint" DEFAULTVALUE="" DESCRIPTION="" '
             'EXPRESSION="" EXPRESSIONTYPE="GENERAL" NAME="CURRVAL" PICTURETEXT="" '
             'PORTTYPE="OUTPUT" PRECISION="10" SCALE="0"/>\n')
    attrs = ('          <TABLEATTRIBUTE NAME="Start Value" VALUE="1"/>\n'
             '          <TABLEATTRIBUTE NAME="Increment By" VALUE="1"/>\n'
             '          <TABLEATTRIBUTE NAME="End Value" VALUE="9223372036854775807"/>\n'
             '          <TABLEATTRIBUTE NAME="Current Value" VALUE="1"/>\n'
             '          <TABLEATTRIBUTE NAME="Cycle" VALUE="NO"/>\n')
    return (f'        <TRANSFORMATION DESCRIPTION="Surrogate key generator" '
            f'ISREUSEDINMULTIPLEMAPPINGS="NO" NAME="{name}" OBJECTVERSION="1" '
            f'REUSABLE="NO" TYPE="Sequence Generator" VERSIONNUMBER="1">\n'
            + ports + attrs +
            '        </TRANSFORMATION>\n')


def joiner(name, master_src, detail_src, ports_xml, condition=""):
    attrs = (f'          <TABLEATTRIBUTE NAME="Join Type" VALUE="Normal Join"/>\n'
             f'          <TABLEATTRIBUTE NAME="Join Condition" VALUE="{xe(condition)}"/>\n'
             f'          <TABLEATTRIBUTE NAME="Sorted Input" VALUE="NO"/>\n'
             f'          <TABLEATTRIBUTE NAME="Tracing Level" VALUE="Normal"/>\n'
             f'          <TABLEATTRIBUTE NAME="Master Source" VALUE="{master_src}"/>\n'
             f'          <TABLEATTRIBUTE NAME="Detail Source" VALUE="{detail_src}"/>\n')
    return (f'        <TRANSFORMATION DESCRIPTION="Joiner: {master_src} x {detail_src}" '
            f'ISREUSEDINMULTIPLEMAPPINGS="NO" NAME="{name}" OBJECTVERSION="1" '
            f'REUSABLE="NO" TYPE="Joiner" VERSIONNUMBER="1">\n'
            + ports_xml + attrs +
            '        </TRANSFORMATION>\n')


def custom_tx(name, ports_xml):
    attrs = ('          <TABLEATTRIBUTE NAME="Module" VALUE="risk_engine.so"/>\n'
             '          <TABLEATTRIBUTE NAME="Function" VALUE="calc_regulatory_capital"/>\n'
             '          <TABLEATTRIBUTE NAME="Tracing Level" VALUE="Normal"/>\n')
    return (f'        <TRANSFORMATION DESCRIPTION="Custom risk engine transformation" '
            f'ISREUSEDINMULTIPLEMAPPINGS="NO" NAME="{name}" OBJECTVERSION="1" '
            f'REUSABLE="NO" TYPE="Custom Transformation" VERSIONNUMBER="1">\n'
            + ports_xml + attrs +
            '        </TRANSFORMATION>\n')


def port(name, dtype="varchar2", precision=100, scale=0,
         port_type="INPUT/OUTPUT", expr="", default=""):
    return (f'          <TRANSFORMFIELD DATATYPE="{dtype}" DEFAULTVALUE="{xe(default)}" '
            f'DESCRIPTION="" EXPRESSION="{xe(expr)}" EXPRESSIONTYPE="GENERAL" '
            f'NAME="{name}" PICTURETEXT="" PORTTYPE="{port_type}" '
            f'PRECISION="{precision}" SCALE="{scale}"/>\n')


def conn(from_inst, from_type, from_field, to_inst, to_type, to_field):
    return (f'          <CONNECTOR FROMFIELD="{from_field}" FROMINSTANCE="{from_inst}" '
            f'FROMINSTANCETYPE="{from_type}" TOFIELD="{to_field}" '
            f'TOINSTANCE="{to_inst}" TOINSTANCETYPE="{to_type}"/>\n')


def mapping_elem(name, description, connectors_xml, load_order_targets):
    lo = "".join(
        f'          <TARGETLOADORDER ORDER="{i+1}" TARGETINSTANCE="{t}"/>\n'
        for i, t in enumerate(load_order_targets)
    )
    return (f'        <MAPPING DESCRIPTION="{description}" ISVALID="YES" '
            f'NAME="{name}" OBJECTVERSION="1" VERSIONNUMBER="1">\n'
            + connectors_xml + lo +
            '        </MAPPING>\n')


def workflow_xml(wf_name, session_name, mapping_name, pre_sql="", post_sql="",
                 commit_type="Source", commit_interval="10000"):
    return wrap(
        f'        <WORKFLOW DESCRIPTION="" ISENABLED="YES" ISVALID="YES" '
        f'NAME="{wf_name}" OBJECTVERSION="1" REUSABLE="NO" '
        f'SCHEDULERNAME="Scheduler" SERVERNAME="" VERSIONNUMBER="1">\n'
        f'          <TASK DESCRIPTION="" ISVALID="YES" NAME="{session_name}" '
        f'OBJECTVERSION="1" REUSABLE="NO" TYPE="Session" VERSIONNUMBER="1">\n'
        f'            <ATTRIBUTE NAME="Mapping Name" VALUE="{mapping_name}"/>\n'
        f'            <ATTRIBUTE NAME="Commit Type" VALUE="{commit_type}"/>\n'
        f'            <ATTRIBUTE NAME="Commit Interval" VALUE="{commit_interval}"/>\n'
        f'            <ATTRIBUTE NAME="Tracing Level" VALUE="Normal"/>\n'
        f'            <ATTRIBUTE NAME="Pre SQL" VALUE="{pre_sql}"/>\n'
        f'            <ATTRIBUTE NAME="Post SQL" VALUE="{post_sql}"/>\n'
        f'          </TASK>\n'
        f'        </WORKFLOW>\n'
    )


# ===========================================================================
# MAPPING 1 — m_dim_product_load  (SIMPLE)
# ===========================================================================

def make_m_dim_product_load():
    src_fields = (
        src_field("PRODUCT_ID", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("PRODUCT_NAME", "varchar2", 200) +
        src_field("CATEGORY_ID", "number", 5, 0) +
        src_field("UNIT_PRICE", "decimal", 12, 2) +
        src_field("CREATED_DATE", "date", 29, 9)
    )
    tgt_fields = (
        tgt_field("PRODUCT_KEY", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("PRODUCT_ID", "number", 10, 0, "NOTNULL", "BUSINESS KEY") +
        tgt_field("PRODUCT_NAME", "varchar2", 200) +
        tgt_field("CATEGORY_ID", "number", 5, 0) +
        tgt_field("UNIT_PRICE", "decimal", 12, 2) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    sq_ports = (
        port("PRODUCT_ID", "number", 10, 0, "OUTPUT") +
        port("PRODUCT_NAME", "varchar2", 200, 0, "OUTPUT") +
        port("CATEGORY_ID", "number", 5, 0, "OUTPUT") +
        port("UNIT_PRICE", "decimal", 12, 2, "OUTPUT") +
        port("CREATED_DATE", "date", 29, 9, "OUTPUT")
    )
    exp_ports = (
        port("PRODUCT_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("PRODUCT_NAME", "varchar2", 200, 0, "INPUT/OUTPUT") +
        port("CATEGORY_ID", "number", 5, 0, "INPUT/OUTPUT") +
        port("UNIT_PRICE", "decimal", 12, 2, "INPUT/OUTPUT") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    connectors = (
        conn("SRC_PRODUCT", "Source Definition", "PRODUCT_ID", "SQ_SRC_PRODUCT", "Source Qualifier", "PRODUCT_ID") +
        conn("SRC_PRODUCT", "Source Definition", "PRODUCT_NAME", "SQ_SRC_PRODUCT", "Source Qualifier", "PRODUCT_NAME") +
        conn("SRC_PRODUCT", "Source Definition", "CATEGORY_ID", "SQ_SRC_PRODUCT", "Source Qualifier", "CATEGORY_ID") +
        conn("SRC_PRODUCT", "Source Definition", "UNIT_PRICE", "SQ_SRC_PRODUCT", "Source Qualifier", "UNIT_PRICE") +
        conn("SRC_PRODUCT", "Source Definition", "CREATED_DATE", "SQ_SRC_PRODUCT", "Source Qualifier", "CREATED_DATE") +
        conn("SQ_SRC_PRODUCT", "Source Qualifier", "PRODUCT_ID", "EXP_PRODUCT", "Expression", "PRODUCT_ID") +
        conn("SQ_SRC_PRODUCT", "Source Qualifier", "PRODUCT_NAME", "EXP_PRODUCT", "Expression", "PRODUCT_NAME") +
        conn("SQ_SRC_PRODUCT", "Source Qualifier", "CATEGORY_ID", "EXP_PRODUCT", "Expression", "CATEGORY_ID") +
        conn("SQ_SRC_PRODUCT", "Source Qualifier", "UNIT_PRICE", "EXP_PRODUCT", "Expression", "UNIT_PRICE") +
        conn("EXP_PRODUCT", "Expression", "PRODUCT_ID", "DIM_PRODUCT", "Target Definition", "PRODUCT_KEY") +
        conn("EXP_PRODUCT", "Expression", "PRODUCT_ID", "DIM_PRODUCT", "Target Definition", "PRODUCT_ID") +
        conn("EXP_PRODUCT", "Expression", "PRODUCT_NAME", "DIM_PRODUCT", "Target Definition", "PRODUCT_NAME") +
        conn("EXP_PRODUCT", "Expression", "CATEGORY_ID", "DIM_PRODUCT", "Target Definition", "CATEGORY_ID") +
        conn("EXP_PRODUCT", "Expression", "UNIT_PRICE", "DIM_PRODUCT", "Target Definition", "UNIT_PRICE") +
        conn("EXP_PRODUCT", "Expression", "LOAD_DATE", "DIM_PRODUCT", "Target Definition", "LOAD_DATE")
    )
    content = (
        source("SRC_PRODUCT", fields_xml=src_fields) +
        target("DIM_PRODUCT", fields_xml=tgt_fields) +
        sq("SQ_SRC_PRODUCT", "SRC_PRODUCT", sq_ports) +
        exp("EXP_PRODUCT", exp_ports, "Derive load date") +
        mapping_elem("m_dim_product_load",
                     "Simple dimension load — product master data",
                     connectors, ["DIM_PRODUCT"])
    )
    return wrap(content)


# ===========================================================================
# MAPPING 2 — m_dim_customer_load  (SIMPLE — groups with #1)
# ===========================================================================

def make_m_dim_customer_load():
    src_fields = (
        src_field("CUSTOMER_ID", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("CUSTOMER_NAME", "varchar2", 200) +
        src_field("EMAIL", "varchar2", 255) +
        src_field("CITY", "varchar2", 100) +
        src_field("STATE_CODE", "varchar2", 10) +
        src_field("SEGMENT", "varchar2", 50)
    )
    tgt_fields = (
        tgt_field("CUSTOMER_KEY", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("CUSTOMER_ID", "number", 10, 0, "NOTNULL", "BUSINESS KEY") +
        tgt_field("CUSTOMER_NAME", "varchar2", 200) +
        tgt_field("EMAIL", "varchar2", 255) +
        tgt_field("CITY", "varchar2", 100) +
        tgt_field("STATE_CODE", "varchar2", 10) +
        tgt_field("SEGMENT", "varchar2", 50) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    sq_ports = (
        port("CUSTOMER_ID", "number", 10, 0, "OUTPUT") +
        port("CUSTOMER_NAME", "varchar2", 200, 0, "OUTPUT") +
        port("EMAIL", "varchar2", 255, 0, "OUTPUT") +
        port("CITY", "varchar2", 100, 0, "OUTPUT") +
        port("STATE_CODE", "varchar2", 10, 0, "OUTPUT") +
        port("SEGMENT", "varchar2", 50, 0, "OUTPUT")
    )
    exp_ports = (
        port("CUSTOMER_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("CUSTOMER_NAME", "varchar2", 200, 0, "INPUT/OUTPUT") +
        port("EMAIL", "varchar2", 255, 0, "INPUT/OUTPUT") +
        port("CITY", "varchar2", 100, 0, "INPUT/OUTPUT") +
        port("STATE_CODE", "varchar2", 10, 0, "INPUT/OUTPUT") +
        port("SEGMENT", "varchar2", 50, 0, "INPUT/OUTPUT") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    connectors = (
        conn("SRC_CUSTOMER", "Source Definition", "CUSTOMER_ID", "SQ_SRC_CUSTOMER", "Source Qualifier", "CUSTOMER_ID") +
        conn("SRC_CUSTOMER", "Source Definition", "CUSTOMER_NAME", "SQ_SRC_CUSTOMER", "Source Qualifier", "CUSTOMER_NAME") +
        conn("SRC_CUSTOMER", "Source Definition", "EMAIL", "SQ_SRC_CUSTOMER", "Source Qualifier", "EMAIL") +
        conn("SRC_CUSTOMER", "Source Definition", "CITY", "SQ_SRC_CUSTOMER", "Source Qualifier", "CITY") +
        conn("SRC_CUSTOMER", "Source Definition", "STATE_CODE", "SQ_SRC_CUSTOMER", "Source Qualifier", "STATE_CODE") +
        conn("SRC_CUSTOMER", "Source Definition", "SEGMENT", "SQ_SRC_CUSTOMER", "Source Qualifier", "SEGMENT") +
        conn("SQ_SRC_CUSTOMER", "Source Qualifier", "CUSTOMER_ID", "EXP_CUSTOMER", "Expression", "CUSTOMER_ID") +
        conn("SQ_SRC_CUSTOMER", "Source Qualifier", "CUSTOMER_NAME", "EXP_CUSTOMER", "Expression", "CUSTOMER_NAME") +
        conn("SQ_SRC_CUSTOMER", "Source Qualifier", "EMAIL", "EXP_CUSTOMER", "Expression", "EMAIL") +
        conn("SQ_SRC_CUSTOMER", "Source Qualifier", "CITY", "EXP_CUSTOMER", "Expression", "CITY") +
        conn("SQ_SRC_CUSTOMER", "Source Qualifier", "STATE_CODE", "EXP_CUSTOMER", "Expression", "STATE_CODE") +
        conn("SQ_SRC_CUSTOMER", "Source Qualifier", "SEGMENT", "EXP_CUSTOMER", "Expression", "SEGMENT") +
        conn("EXP_CUSTOMER", "Expression", "CUSTOMER_ID", "DIM_CUSTOMER", "Target Definition", "CUSTOMER_KEY") +
        conn("EXP_CUSTOMER", "Expression", "CUSTOMER_ID", "DIM_CUSTOMER", "Target Definition", "CUSTOMER_ID") +
        conn("EXP_CUSTOMER", "Expression", "CUSTOMER_NAME", "DIM_CUSTOMER", "Target Definition", "CUSTOMER_NAME") +
        conn("EXP_CUSTOMER", "Expression", "EMAIL", "DIM_CUSTOMER", "Target Definition", "EMAIL") +
        conn("EXP_CUSTOMER", "Expression", "CITY", "DIM_CUSTOMER", "Target Definition", "CITY") +
        conn("EXP_CUSTOMER", "Expression", "STATE_CODE", "DIM_CUSTOMER", "Target Definition", "STATE_CODE") +
        conn("EXP_CUSTOMER", "Expression", "SEGMENT", "DIM_CUSTOMER", "Target Definition", "SEGMENT") +
        conn("EXP_CUSTOMER", "Expression", "LOAD_DATE", "DIM_CUSTOMER", "Target Definition", "LOAD_DATE")
    )
    content = (
        source("SRC_CUSTOMER", fields_xml=src_fields) +
        target("DIM_CUSTOMER", fields_xml=tgt_fields) +
        sq("SQ_SRC_CUSTOMER", "SRC_CUSTOMER", sq_ports) +
        exp("EXP_CUSTOMER", exp_ports, "Derive load date for customer dimension") +
        mapping_elem("m_dim_customer_load",
                     "Simple dimension load — customer master data",
                     connectors, ["DIM_CUSTOMER"])
    )
    return wrap(content)


# ===========================================================================
# MAPPING 3 — m_dim_date_load  (SIMPLE — groups with #1 & #2)
# ===========================================================================

def make_m_dim_date_load():
    src_fields = (
        src_field("DATE_KEY", "number", 8, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("FULL_DATE", "date", 29, 9) +
        src_field("DAY_OF_WEEK", "varchar2", 20) +
        src_field("MONTH_NAME", "varchar2", 20) +
        src_field("QUARTER", "number", 1, 0) +
        src_field("FISCAL_YEAR", "number", 4, 0)
    )
    tgt_fields = (
        tgt_field("DATE_KEY", "number", 8, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("FULL_DATE", "date", 29, 9) +
        tgt_field("DAY_OF_WEEK", "varchar2", 20) +
        tgt_field("MONTH_NAME", "varchar2", 20) +
        tgt_field("QUARTER", "number", 1, 0) +
        tgt_field("FISCAL_YEAR", "number", 4, 0) +
        tgt_field("IS_WEEKEND", "varchar2", 1) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    sq_ports = (
        port("DATE_KEY", "number", 8, 0, "OUTPUT") +
        port("FULL_DATE", "date", 29, 9, "OUTPUT") +
        port("DAY_OF_WEEK", "varchar2", 20, 0, "OUTPUT") +
        port("MONTH_NAME", "varchar2", 20, 0, "OUTPUT") +
        port("QUARTER", "number", 1, 0, "OUTPUT") +
        port("FISCAL_YEAR", "number", 4, 0, "OUTPUT")
    )
    exp_ports = (
        port("DATE_KEY", "number", 8, 0, "INPUT/OUTPUT") +
        port("FULL_DATE", "date", 29, 9, "INPUT/OUTPUT") +
        port("DAY_OF_WEEK", "varchar2", 20, 0, "INPUT/OUTPUT") +
        port("MONTH_NAME", "varchar2", 20, 0, "INPUT/OUTPUT") +
        port("QUARTER", "number", 1, 0, "INPUT/OUTPUT") +
        port("FISCAL_YEAR", "number", 4, 0, "INPUT/OUTPUT") +
        port("IS_WEEKEND", "varchar2", 1, 0, "OUTPUT",
             expr="IIF(DAY_OF_WEEK IN ('Saturday','Sunday'),'Y','N')") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    connectors = (
        conn("SRC_DATE", "Source Definition", "DATE_KEY", "SQ_SRC_DATE", "Source Qualifier", "DATE_KEY") +
        conn("SRC_DATE", "Source Definition", "FULL_DATE", "SQ_SRC_DATE", "Source Qualifier", "FULL_DATE") +
        conn("SRC_DATE", "Source Definition", "DAY_OF_WEEK", "SQ_SRC_DATE", "Source Qualifier", "DAY_OF_WEEK") +
        conn("SRC_DATE", "Source Definition", "MONTH_NAME", "SQ_SRC_DATE", "Source Qualifier", "MONTH_NAME") +
        conn("SRC_DATE", "Source Definition", "QUARTER", "SQ_SRC_DATE", "Source Qualifier", "QUARTER") +
        conn("SRC_DATE", "Source Definition", "FISCAL_YEAR", "SQ_SRC_DATE", "Source Qualifier", "FISCAL_YEAR") +
        conn("SQ_SRC_DATE", "Source Qualifier", "DATE_KEY", "EXP_DATE", "Expression", "DATE_KEY") +
        conn("SQ_SRC_DATE", "Source Qualifier", "FULL_DATE", "EXP_DATE", "Expression", "FULL_DATE") +
        conn("SQ_SRC_DATE", "Source Qualifier", "DAY_OF_WEEK", "EXP_DATE", "Expression", "DAY_OF_WEEK") +
        conn("SQ_SRC_DATE", "Source Qualifier", "MONTH_NAME", "EXP_DATE", "Expression", "MONTH_NAME") +
        conn("SQ_SRC_DATE", "Source Qualifier", "QUARTER", "EXP_DATE", "Expression", "QUARTER") +
        conn("SQ_SRC_DATE", "Source Qualifier", "FISCAL_YEAR", "EXP_DATE", "Expression", "FISCAL_YEAR") +
        conn("EXP_DATE", "Expression", "DATE_KEY", "DIM_DATE", "Target Definition", "DATE_KEY") +
        conn("EXP_DATE", "Expression", "FULL_DATE", "DIM_DATE", "Target Definition", "FULL_DATE") +
        conn("EXP_DATE", "Expression", "DAY_OF_WEEK", "DIM_DATE", "Target Definition", "DAY_OF_WEEK") +
        conn("EXP_DATE", "Expression", "MONTH_NAME", "DIM_DATE", "Target Definition", "MONTH_NAME") +
        conn("EXP_DATE", "Expression", "QUARTER", "DIM_DATE", "Target Definition", "QUARTER") +
        conn("EXP_DATE", "Expression", "FISCAL_YEAR", "DIM_DATE", "Target Definition", "FISCAL_YEAR") +
        conn("EXP_DATE", "Expression", "IS_WEEKEND", "DIM_DATE", "Target Definition", "IS_WEEKEND") +
        conn("EXP_DATE", "Expression", "LOAD_DATE", "DIM_DATE", "Target Definition", "LOAD_DATE")
    )
    content = (
        source("SRC_DATE", fields_xml=src_fields) +
        target("DIM_DATE", fields_xml=tgt_fields) +
        sq("SQ_SRC_DATE", "SRC_DATE", sq_ports) +
        exp("EXP_DATE", exp_ports, "Derive weekend flag and load date") +
        mapping_elem("m_dim_date_load",
                     "Simple dimension load — date/calendar dimension",
                     connectors, ["DIM_DATE"])
    )
    return wrap(content)


# ===========================================================================
# MAPPING 4 — m_fact_sales_daily  (MEDIUM — SQ with SQL + two lookups)
# ===========================================================================

def make_m_fact_sales_daily():
    src_fields = (
        src_field("ORDER_ID", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("ORDER_DATE", "date", 29, 9) +
        src_field("CUSTOMER_ID", "number", 10, 0) +
        src_field("PRODUCT_ID", "number", 10, 0) +
        src_field("QUANTITY", "number", 6, 0) +
        src_field("UNIT_PRICE", "decimal", 12, 2) +
        src_field("DISCOUNT_PCT", "decimal", 5, 2)
    )
    tgt_fields = (
        tgt_field("SALES_KEY", "number", 15, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("ORDER_DATE_KEY", "number", 8, 0) +
        tgt_field("CUSTOMER_KEY", "number", 10, 0) +
        tgt_field("PRODUCT_KEY", "number", 10, 0) +
        tgt_field("QUANTITY", "number", 6, 0) +
        tgt_field("GROSS_AMOUNT", "decimal", 14, 2) +
        tgt_field("NET_AMOUNT", "decimal", 14, 2) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    sql_override = (
        "SELECT o.ORDER_ID, o.ORDER_DATE, o.CUSTOMER_ID, o.PRODUCT_ID, "
        "oi.QUANTITY, oi.UNIT_PRICE, oi.DISCOUNT_PCT "
        "FROM SRC_ORDERS o "
        "INNER JOIN SRC_ORDER_ITEMS oi ON o.ORDER_ID = oi.ORDER_ID "
        "WHERE o.ORDER_DATE >= TRUNC(SYSDATE) - 1"
    )
    sq_ports = (
        port("ORDER_ID", "number", 10, 0, "OUTPUT") +
        port("ORDER_DATE", "date", 29, 9, "OUTPUT") +
        port("CUSTOMER_ID", "number", 10, 0, "OUTPUT") +
        port("PRODUCT_ID", "number", 10, 0, "OUTPUT") +
        port("QUANTITY", "number", 6, 0, "OUTPUT") +
        port("UNIT_PRICE", "decimal", 12, 2, "OUTPUT") +
        port("DISCOUNT_PCT", "decimal", 5, 2, "OUTPUT")
    )
    lkp_cust_ports = (
        port("IN_CUSTOMER_ID", "number", 10, 0, "INPUT") +
        port("OUT_CUSTOMER_KEY", "number", 10, 0, "OUTPUT") +
        port("LKP_CUSTOMER_ID", "number", 10, 0, "INPUT")
    )
    lkp_prod_ports = (
        port("IN_PRODUCT_ID", "number", 10, 0, "INPUT") +
        port("OUT_PRODUCT_KEY", "number", 10, 0, "OUTPUT") +
        port("LKP_PRODUCT_ID", "number", 10, 0, "INPUT")
    )
    exp_ports = (
        port("ORDER_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("ORDER_DATE", "date", 29, 9, "INPUT/OUTPUT") +
        port("CUSTOMER_KEY", "number", 10, 0, "INPUT/OUTPUT") +
        port("PRODUCT_KEY", "number", 10, 0, "INPUT/OUTPUT") +
        port("QUANTITY", "number", 6, 0, "INPUT/OUTPUT") +
        port("UNIT_PRICE", "decimal", 12, 2, "INPUT/OUTPUT") +
        port("DISCOUNT_PCT", "decimal", 5, 2, "INPUT/OUTPUT") +
        port("GROSS_AMOUNT", "decimal", 14, 2, "OUTPUT",
             expr="QUANTITY * UNIT_PRICE") +
        port("NET_AMOUNT", "decimal", 14, 2, "OUTPUT",
             expr="QUANTITY * UNIT_PRICE * (1 - DISCOUNT_PCT / 100)") +
        port("ORDER_DATE_KEY", "number", 8, 0, "OUTPUT",
             expr="TO_NUMBER(TO_CHAR(ORDER_DATE,'YYYYMMDD'))") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    connectors = (
        conn("SRC_ORDERS", "Source Definition", "ORDER_ID", "SQ_ORDERS", "Source Qualifier", "ORDER_ID") +
        conn("SRC_ORDERS", "Source Definition", "ORDER_DATE", "SQ_ORDERS", "Source Qualifier", "ORDER_DATE") +
        conn("SRC_ORDERS", "Source Definition", "CUSTOMER_ID", "SQ_ORDERS", "Source Qualifier", "CUSTOMER_ID") +
        conn("SRC_ORDERS", "Source Definition", "PRODUCT_ID", "SQ_ORDERS", "Source Qualifier", "PRODUCT_ID") +
        conn("SRC_ORDERS", "Source Definition", "QUANTITY", "SQ_ORDERS", "Source Qualifier", "QUANTITY") +
        conn("SRC_ORDERS", "Source Definition", "UNIT_PRICE", "SQ_ORDERS", "Source Qualifier", "UNIT_PRICE") +
        conn("SRC_ORDERS", "Source Definition", "DISCOUNT_PCT", "SQ_ORDERS", "Source Qualifier", "DISCOUNT_PCT") +
        conn("SQ_ORDERS", "Source Qualifier", "CUSTOMER_ID", "LKP_CUSTOMER", "Lookup Procedure", "IN_CUSTOMER_ID") +
        conn("SQ_ORDERS", "Source Qualifier", "PRODUCT_ID", "LKP_PRODUCT", "Lookup Procedure", "IN_PRODUCT_ID") +
        conn("LKP_CUSTOMER", "Lookup Procedure", "OUT_CUSTOMER_KEY", "EXP_SALES", "Expression", "CUSTOMER_KEY") +
        conn("LKP_PRODUCT", "Lookup Procedure", "OUT_PRODUCT_KEY", "EXP_SALES", "Expression", "PRODUCT_KEY") +
        conn("SQ_ORDERS", "Source Qualifier", "ORDER_ID", "EXP_SALES", "Expression", "ORDER_ID") +
        conn("SQ_ORDERS", "Source Qualifier", "ORDER_DATE", "EXP_SALES", "Expression", "ORDER_DATE") +
        conn("SQ_ORDERS", "Source Qualifier", "QUANTITY", "EXP_SALES", "Expression", "QUANTITY") +
        conn("SQ_ORDERS", "Source Qualifier", "UNIT_PRICE", "EXP_SALES", "Expression", "UNIT_PRICE") +
        conn("SQ_ORDERS", "Source Qualifier", "DISCOUNT_PCT", "EXP_SALES", "Expression", "DISCOUNT_PCT") +
        conn("EXP_SALES", "Expression", "ORDER_ID", "FACT_SALES_DAILY", "Target Definition", "SALES_KEY") +
        conn("EXP_SALES", "Expression", "ORDER_DATE_KEY", "FACT_SALES_DAILY", "Target Definition", "ORDER_DATE_KEY") +
        conn("EXP_SALES", "Expression", "CUSTOMER_KEY", "FACT_SALES_DAILY", "Target Definition", "CUSTOMER_KEY") +
        conn("EXP_SALES", "Expression", "PRODUCT_KEY", "FACT_SALES_DAILY", "Target Definition", "PRODUCT_KEY") +
        conn("EXP_SALES", "Expression", "QUANTITY", "FACT_SALES_DAILY", "Target Definition", "QUANTITY") +
        conn("EXP_SALES", "Expression", "GROSS_AMOUNT", "FACT_SALES_DAILY", "Target Definition", "GROSS_AMOUNT") +
        conn("EXP_SALES", "Expression", "NET_AMOUNT", "FACT_SALES_DAILY", "Target Definition", "NET_AMOUNT") +
        conn("EXP_SALES", "Expression", "LOAD_DATE", "FACT_SALES_DAILY", "Target Definition", "LOAD_DATE")
    )
    content = (
        source("SRC_ORDERS", fields_xml=src_fields) +
        target("FACT_SALES_DAILY", fields_xml=tgt_fields) +
        sq("SQ_ORDERS", "SRC_ORDERS", sq_ports, sql=sql_override) +
        lkp("LKP_CUSTOMER", "DIM_CUSTOMER", lkp_cust_ports, "DIM_CUSTOMER.CUSTOMER_ID = IN_CUSTOMER_ID") +
        lkp("LKP_PRODUCT", "DIM_PRODUCT", lkp_prod_ports, "DIM_PRODUCT.PRODUCT_ID = IN_PRODUCT_ID") +
        exp("EXP_SALES", exp_ports, "Calculate gross/net amounts and date key") +
        mapping_elem("m_fact_sales_daily",
                     "Medium fact load — daily sales with lookup enrichment and SQL override",
                     connectors, ["FACT_SALES_DAILY"])
    )
    return wrap(content)


# ===========================================================================
# MAPPING 5 — m_agg_monthly_summary  (MEDIUM — aggregation)
# ===========================================================================

def make_m_agg_monthly_summary():
    src_fields = (
        src_field("SALES_KEY", "number", 15, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("ORDER_DATE_KEY", "number", 8, 0) +
        src_field("CUSTOMER_KEY", "number", 10, 0) +
        src_field("PRODUCT_KEY", "number", 10, 0) +
        src_field("QUANTITY", "number", 6, 0) +
        src_field("NET_AMOUNT", "decimal", 14, 2)
    )
    tgt_fields = (
        tgt_field("MONTH_KEY", "number", 6, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("CUSTOMER_KEY", "number", 10, 0) +
        tgt_field("TOTAL_ORDERS", "number", 10, 0) +
        tgt_field("TOTAL_QUANTITY", "number", 12, 0) +
        tgt_field("TOTAL_NET_AMOUNT", "decimal", 16, 2) +
        tgt_field("AVG_ORDER_VALUE", "decimal", 14, 2) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    sq_ports = (
        port("ORDER_DATE_KEY", "number", 8, 0, "OUTPUT") +
        port("CUSTOMER_KEY", "number", 10, 0, "OUTPUT") +
        port("QUANTITY", "number", 6, 0, "OUTPUT") +
        port("NET_AMOUNT", "decimal", 14, 2, "OUTPUT")
    )
    agg_ports = (
        port("ORDER_DATE_KEY", "number", 8, 0, "INPUT/OUTPUT") +
        port("CUSTOMER_KEY", "number", 10, 0, "INPUT/OUTPUT") +
        port("TOTAL_ORDERS", "number", 10, 0, "OUTPUT", expr="COUNT(ORDER_DATE_KEY)") +
        port("TOTAL_QUANTITY", "number", 12, 0, "OUTPUT", expr="SUM(QUANTITY)") +
        port("TOTAL_NET_AMOUNT", "decimal", 16, 2, "OUTPUT", expr="SUM(NET_AMOUNT)") +
        port("AVG_ORDER_VALUE", "decimal", 14, 2, "OUTPUT", expr="AVG(NET_AMOUNT)")
    )
    exp_ports = (
        port("ORDER_DATE_KEY", "number", 8, 0, "INPUT/OUTPUT") +
        port("CUSTOMER_KEY", "number", 10, 0, "INPUT/OUTPUT") +
        port("TOTAL_ORDERS", "number", 10, 0, "INPUT/OUTPUT") +
        port("TOTAL_QUANTITY", "number", 12, 0, "INPUT/OUTPUT") +
        port("TOTAL_NET_AMOUNT", "decimal", 16, 2, "INPUT/OUTPUT") +
        port("AVG_ORDER_VALUE", "decimal", 14, 2, "INPUT/OUTPUT") +
        port("MONTH_KEY", "number", 6, 0, "OUTPUT",
             expr="TRUNC(ORDER_DATE_KEY / 100)") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    connectors = (
        conn("FACT_SALES_DAILY", "Source Definition", "ORDER_DATE_KEY", "SQ_FACT_SALES", "Source Qualifier", "ORDER_DATE_KEY") +
        conn("FACT_SALES_DAILY", "Source Definition", "CUSTOMER_KEY", "SQ_FACT_SALES", "Source Qualifier", "CUSTOMER_KEY") +
        conn("FACT_SALES_DAILY", "Source Definition", "QUANTITY", "SQ_FACT_SALES", "Source Qualifier", "QUANTITY") +
        conn("FACT_SALES_DAILY", "Source Definition", "NET_AMOUNT", "SQ_FACT_SALES", "Source Qualifier", "NET_AMOUNT") +
        conn("SQ_FACT_SALES", "Source Qualifier", "ORDER_DATE_KEY", "AGG_MONTHLY", "Aggregator", "ORDER_DATE_KEY") +
        conn("SQ_FACT_SALES", "Source Qualifier", "CUSTOMER_KEY", "AGG_MONTHLY", "Aggregator", "CUSTOMER_KEY") +
        conn("SQ_FACT_SALES", "Source Qualifier", "QUANTITY", "AGG_MONTHLY", "Aggregator", "TOTAL_QUANTITY") +
        conn("SQ_FACT_SALES", "Source Qualifier", "NET_AMOUNT", "AGG_MONTHLY", "Aggregator", "TOTAL_NET_AMOUNT") +
        conn("AGG_MONTHLY", "Aggregator", "ORDER_DATE_KEY", "EXP_FINAL", "Expression", "ORDER_DATE_KEY") +
        conn("AGG_MONTHLY", "Aggregator", "CUSTOMER_KEY", "EXP_FINAL", "Expression", "CUSTOMER_KEY") +
        conn("AGG_MONTHLY", "Aggregator", "TOTAL_ORDERS", "EXP_FINAL", "Expression", "TOTAL_ORDERS") +
        conn("AGG_MONTHLY", "Aggregator", "TOTAL_QUANTITY", "EXP_FINAL", "Expression", "TOTAL_QUANTITY") +
        conn("AGG_MONTHLY", "Aggregator", "TOTAL_NET_AMOUNT", "EXP_FINAL", "Expression", "TOTAL_NET_AMOUNT") +
        conn("AGG_MONTHLY", "Aggregator", "AVG_ORDER_VALUE", "EXP_FINAL", "Expression", "AVG_ORDER_VALUE") +
        conn("EXP_FINAL", "Expression", "MONTH_KEY", "AGG_MONTHLY_SALES", "Target Definition", "MONTH_KEY") +
        conn("EXP_FINAL", "Expression", "CUSTOMER_KEY", "AGG_MONTHLY_SALES", "Target Definition", "CUSTOMER_KEY") +
        conn("EXP_FINAL", "Expression", "TOTAL_ORDERS", "AGG_MONTHLY_SALES", "Target Definition", "TOTAL_ORDERS") +
        conn("EXP_FINAL", "Expression", "TOTAL_QUANTITY", "AGG_MONTHLY_SALES", "Target Definition", "TOTAL_QUANTITY") +
        conn("EXP_FINAL", "Expression", "TOTAL_NET_AMOUNT", "AGG_MONTHLY_SALES", "Target Definition", "TOTAL_NET_AMOUNT") +
        conn("EXP_FINAL", "Expression", "AVG_ORDER_VALUE", "AGG_MONTHLY_SALES", "Target Definition", "AVG_ORDER_VALUE") +
        conn("EXP_FINAL", "Expression", "LOAD_DATE", "AGG_MONTHLY_SALES", "Target Definition", "LOAD_DATE")
    )
    content = (
        source("FACT_SALES_DAILY", fields_xml=src_fields) +
        target("AGG_MONTHLY_SALES", fields_xml=tgt_fields) +
        sq("SQ_FACT_SALES", "FACT_SALES_DAILY", sq_ports) +
        agg("AGG_MONTHLY", agg_ports) +
        exp("EXP_FINAL", exp_ports, "Derive month key from date key") +
        mapping_elem("m_agg_monthly_summary",
                     "Medium aggregation — monthly sales rollup with GROUP BY",
                     connectors, ["AGG_MONTHLY_SALES"])
    )
    return wrap(content)


# ===========================================================================
# MAPPING 6 — m_router_order_status  (MEDIUM — router/branching)
# ===========================================================================

def make_m_router_order_status():
    src_fields = (
        src_field("ORDER_ID", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("STATUS", "varchar2", 20) +
        src_field("CUSTOMER_ID", "number", 10, 0) +
        src_field("TOTAL_AMOUNT", "decimal", 14, 2) +
        src_field("ORDER_DATE", "date", 29, 9)
    )
    tgt_active_fields = (
        tgt_field("ORDER_ID", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("CUSTOMER_ID", "number", 10, 0) +
        tgt_field("TOTAL_AMOUNT", "decimal", 14, 2) +
        tgt_field("ORDER_DATE", "date", 29, 9) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    tgt_closed_fields = (
        tgt_field("ORDER_ID", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("CUSTOMER_ID", "number", 10, 0) +
        tgt_field("TOTAL_AMOUNT", "decimal", 14, 2) +
        tgt_field("ORDER_DATE", "date", 29, 9) +
        tgt_field("CLOSED_DATE", "date", 29, 9) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    sq_ports = (
        port("ORDER_ID", "number", 10, 0, "OUTPUT") +
        port("STATUS", "varchar2", 20, 0, "OUTPUT") +
        port("CUSTOMER_ID", "number", 10, 0, "OUTPUT") +
        port("TOTAL_AMOUNT", "decimal", 14, 2, "OUTPUT") +
        port("ORDER_DATE", "date", 29, 9, "OUTPUT")
    )
    router_ports = (
        port("ORDER_ID", "number", 10, 0, "INPUT") +
        port("STATUS", "varchar2", 20, 0, "INPUT") +
        port("CUSTOMER_ID", "number", 10, 0, "INPUT") +
        port("TOTAL_AMOUNT", "decimal", 14, 2, "INPUT") +
        port("ORDER_DATE", "date", 29, 9, "INPUT")
    )
    router_groups = (
        '          <GROUPBYPORT CONDITION="STATUS IN (\'PENDING\',\'PROCESSING\')" NAME="GRP_ACTIVE"/>\n'
        '          <GROUPBYPORT CONDITION="STATUS = \'CLOSED\'" NAME="GRP_CLOSED"/>\n'
    )
    exp_active_ports = (
        port("ORDER_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("CUSTOMER_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("TOTAL_AMOUNT", "decimal", 14, 2, "INPUT/OUTPUT") +
        port("ORDER_DATE", "date", 29, 9, "INPUT/OUTPUT") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    exp_closed_ports = (
        port("ORDER_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("CUSTOMER_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("TOTAL_AMOUNT", "decimal", 14, 2, "INPUT/OUTPUT") +
        port("ORDER_DATE", "date", 29, 9, "INPUT/OUTPUT") +
        port("CLOSED_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    connectors = (
        conn("SRC_ORDERS_STATUS", "Source Definition", "ORDER_ID", "SQ_ORDERS_STATUS", "Source Qualifier", "ORDER_ID") +
        conn("SRC_ORDERS_STATUS", "Source Definition", "STATUS", "SQ_ORDERS_STATUS", "Source Qualifier", "STATUS") +
        conn("SRC_ORDERS_STATUS", "Source Definition", "CUSTOMER_ID", "SQ_ORDERS_STATUS", "Source Qualifier", "CUSTOMER_ID") +
        conn("SRC_ORDERS_STATUS", "Source Definition", "TOTAL_AMOUNT", "SQ_ORDERS_STATUS", "Source Qualifier", "TOTAL_AMOUNT") +
        conn("SRC_ORDERS_STATUS", "Source Definition", "ORDER_DATE", "SQ_ORDERS_STATUS", "Source Qualifier", "ORDER_DATE") +
        conn("SQ_ORDERS_STATUS", "Source Qualifier", "ORDER_ID", "RTR_STATUS", "Router", "ORDER_ID") +
        conn("SQ_ORDERS_STATUS", "Source Qualifier", "STATUS", "RTR_STATUS", "Router", "STATUS") +
        conn("SQ_ORDERS_STATUS", "Source Qualifier", "CUSTOMER_ID", "RTR_STATUS", "Router", "CUSTOMER_ID") +
        conn("SQ_ORDERS_STATUS", "Source Qualifier", "TOTAL_AMOUNT", "RTR_STATUS", "Router", "TOTAL_AMOUNT") +
        conn("SQ_ORDERS_STATUS", "Source Qualifier", "ORDER_DATE", "RTR_STATUS", "Router", "ORDER_DATE") +
        conn("RTR_STATUS", "Router", "ORDER_ID", "EXP_ACTIVE", "Expression", "ORDER_ID") +
        conn("RTR_STATUS", "Router", "CUSTOMER_ID", "EXP_ACTIVE", "Expression", "CUSTOMER_ID") +
        conn("RTR_STATUS", "Router", "TOTAL_AMOUNT", "EXP_ACTIVE", "Expression", "TOTAL_AMOUNT") +
        conn("RTR_STATUS", "Router", "ORDER_DATE", "EXP_ACTIVE", "Expression", "ORDER_DATE") +
        conn("RTR_STATUS", "Router", "ORDER_ID", "EXP_CLOSED", "Expression", "ORDER_ID") +
        conn("RTR_STATUS", "Router", "CUSTOMER_ID", "EXP_CLOSED", "Expression", "CUSTOMER_ID") +
        conn("RTR_STATUS", "Router", "TOTAL_AMOUNT", "EXP_CLOSED", "Expression", "TOTAL_AMOUNT") +
        conn("RTR_STATUS", "Router", "ORDER_DATE", "EXP_CLOSED", "Expression", "ORDER_DATE") +
        conn("EXP_ACTIVE", "Expression", "ORDER_ID", "FACT_ORDERS_ACTIVE", "Target Definition", "ORDER_ID") +
        conn("EXP_ACTIVE", "Expression", "CUSTOMER_ID", "FACT_ORDERS_ACTIVE", "Target Definition", "CUSTOMER_ID") +
        conn("EXP_ACTIVE", "Expression", "TOTAL_AMOUNT", "FACT_ORDERS_ACTIVE", "Target Definition", "TOTAL_AMOUNT") +
        conn("EXP_ACTIVE", "Expression", "ORDER_DATE", "FACT_ORDERS_ACTIVE", "Target Definition", "ORDER_DATE") +
        conn("EXP_ACTIVE", "Expression", "LOAD_DATE", "FACT_ORDERS_ACTIVE", "Target Definition", "LOAD_DATE") +
        conn("EXP_CLOSED", "Expression", "ORDER_ID", "FACT_ORDERS_CLOSED", "Target Definition", "ORDER_ID") +
        conn("EXP_CLOSED", "Expression", "CUSTOMER_ID", "FACT_ORDERS_CLOSED", "Target Definition", "CUSTOMER_ID") +
        conn("EXP_CLOSED", "Expression", "TOTAL_AMOUNT", "FACT_ORDERS_CLOSED", "Target Definition", "TOTAL_AMOUNT") +
        conn("EXP_CLOSED", "Expression", "ORDER_DATE", "FACT_ORDERS_CLOSED", "Target Definition", "ORDER_DATE") +
        conn("EXP_CLOSED", "Expression", "CLOSED_DATE", "FACT_ORDERS_CLOSED", "Target Definition", "CLOSED_DATE") +
        conn("EXP_CLOSED", "Expression", "LOAD_DATE", "FACT_ORDERS_CLOSED", "Target Definition", "LOAD_DATE")
    )
    content = (
        source("SRC_ORDERS_STATUS", fields_xml=src_fields) +
        target("FACT_ORDERS_ACTIVE", fields_xml=tgt_active_fields) +
        target("FACT_ORDERS_CLOSED", fields_xml=tgt_closed_fields) +
        sq("SQ_ORDERS_STATUS", "SRC_ORDERS_STATUS", sq_ports) +
        router("RTR_STATUS", router_ports, router_groups) +
        exp("EXP_ACTIVE", exp_active_ports, "Active order enrichment") +
        exp("EXP_CLOSED", exp_closed_ports, "Closed order enrichment with close date") +
        mapping_elem("m_router_order_status",
                     "Medium routing — split orders to active/closed targets by status",
                     connectors, ["FACT_ORDERS_ACTIVE", "FACT_ORDERS_CLOSED"])
    )
    return wrap(content)


# ===========================================================================
# MAPPING 7 — m_dim_customer_scd2  (HIGH — SCD Type 2)
# ===========================================================================

def make_m_dim_customer_scd2():
    src_fields = (
        src_field("CUSTOMER_ID", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("CUSTOMER_NAME", "varchar2", 200) +
        src_field("EMAIL", "varchar2", 255) +
        src_field("CREDIT_LIMIT", "decimal", 12, 2) +
        src_field("SEGMENT", "varchar2", 50) +
        src_field("LAST_UPDATED", "date", 29, 9)
    )
    tgt_fields = (
        tgt_field("CUSTOMER_HIST_KEY", "number", 15, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("CUSTOMER_ID", "number", 10, 0, "NOTNULL", "BUSINESS KEY") +
        tgt_field("CUSTOMER_NAME", "varchar2", 200) +
        tgt_field("EMAIL", "varchar2", 255) +
        tgt_field("CREDIT_LIMIT", "decimal", 12, 2) +
        tgt_field("SEGMENT", "varchar2", 50) +
        tgt_field("EFF_START_DATE", "date", 29, 9) +
        tgt_field("EFF_END_DATE", "date", 29, 9) +
        tgt_field("IS_CURRENT", "varchar2", 1) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    sq_ports = (
        port("CUSTOMER_ID", "number", 10, 0, "OUTPUT") +
        port("CUSTOMER_NAME", "varchar2", 200, 0, "OUTPUT") +
        port("EMAIL", "varchar2", 255, 0, "OUTPUT") +
        port("CREDIT_LIMIT", "decimal", 12, 2, "OUTPUT") +
        port("SEGMENT", "varchar2", 50, 0, "OUTPUT") +
        port("LAST_UPDATED", "date", 29, 9, "OUTPUT")
    )
    lkp_ports = (
        port("IN_CUSTOMER_ID", "number", 10, 0, "INPUT") +
        port("OUT_HIST_KEY", "number", 15, 0, "OUTPUT") +
        port("OUT_EFF_START", "date", 29, 9, "OUTPUT") +
        port("OUT_IS_CURRENT", "varchar2", 1, 0, "OUTPUT") +
        port("LKP_CUSTOMER_ID", "number", 10, 0, "INPUT")
    )
    exp_ports = (
        port("CUSTOMER_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("CUSTOMER_NAME", "varchar2", 200, 0, "INPUT/OUTPUT") +
        port("EMAIL", "varchar2", 255, 0, "INPUT/OUTPUT") +
        port("CREDIT_LIMIT", "decimal", 12, 2, "INPUT/OUTPUT") +
        port("SEGMENT", "varchar2", 50, 0, "INPUT/OUTPUT") +
        port("EXISTING_HIST_KEY", "number", 15, 0, "INPUT") +
        port("EFF_START_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE") +
        port("EFF_END_DATE", "date", 29, 9, "OUTPUT",
             expr="IIF(ISNULL(EXISTING_HIST_KEY), TO_DATE('9999-12-31','YYYY-MM-DD'), SYSDATE - 1/86400)") +
        port("IS_CURRENT", "varchar2", 1, 0, "OUTPUT",
             expr="IIF(ISNULL(EXISTING_HIST_KEY),'Y','N')") +
        port("DD_UPDATE_FLAG", "number", 1, 0, "OUTPUT",
             expr="IIF(ISNULL(EXISTING_HIST_KEY), DD_INSERT, DD_UPDATE)") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    upd_ports = (
        port("CUSTOMER_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("CUSTOMER_NAME", "varchar2", 200, 0, "INPUT/OUTPUT") +
        port("EMAIL", "varchar2", 255, 0, "INPUT/OUTPUT") +
        port("CREDIT_LIMIT", "decimal", 12, 2, "INPUT/OUTPUT") +
        port("SEGMENT", "varchar2", 50, 0, "INPUT/OUTPUT") +
        port("EFF_START_DATE", "date", 29, 9, "INPUT/OUTPUT") +
        port("EFF_END_DATE", "date", 29, 9, "INPUT/OUTPUT") +
        port("IS_CURRENT", "varchar2", 1, 0, "INPUT/OUTPUT") +
        port("DD_UPDATE_FLAG", "number", 1, 0, "INPUT") +
        port("LOAD_DATE", "date", 29, 9, "INPUT/OUTPUT")
    )
    connectors = (
        conn("SRC_CUSTOMER_UPDATES", "Source Definition", "CUSTOMER_ID", "SQ_CUSTOMER_UPDATES", "Source Qualifier", "CUSTOMER_ID") +
        conn("SRC_CUSTOMER_UPDATES", "Source Definition", "CUSTOMER_NAME", "SQ_CUSTOMER_UPDATES", "Source Qualifier", "CUSTOMER_NAME") +
        conn("SRC_CUSTOMER_UPDATES", "Source Definition", "EMAIL", "SQ_CUSTOMER_UPDATES", "Source Qualifier", "EMAIL") +
        conn("SRC_CUSTOMER_UPDATES", "Source Definition", "CREDIT_LIMIT", "SQ_CUSTOMER_UPDATES", "Source Qualifier", "CREDIT_LIMIT") +
        conn("SRC_CUSTOMER_UPDATES", "Source Definition", "SEGMENT", "SQ_CUSTOMER_UPDATES", "Source Qualifier", "SEGMENT") +
        conn("SRC_CUSTOMER_UPDATES", "Source Definition", "LAST_UPDATED", "SQ_CUSTOMER_UPDATES", "Source Qualifier", "LAST_UPDATED") +
        conn("SQ_CUSTOMER_UPDATES", "Source Qualifier", "CUSTOMER_ID", "LKP_EXISTING_CUSTOMER", "Lookup Procedure", "IN_CUSTOMER_ID") +
        conn("LKP_EXISTING_CUSTOMER", "Lookup Procedure", "OUT_HIST_KEY", "EXP_SCD2_LOGIC", "Expression", "EXISTING_HIST_KEY") +
        conn("SQ_CUSTOMER_UPDATES", "Source Qualifier", "CUSTOMER_ID", "EXP_SCD2_LOGIC", "Expression", "CUSTOMER_ID") +
        conn("SQ_CUSTOMER_UPDATES", "Source Qualifier", "CUSTOMER_NAME", "EXP_SCD2_LOGIC", "Expression", "CUSTOMER_NAME") +
        conn("SQ_CUSTOMER_UPDATES", "Source Qualifier", "EMAIL", "EXP_SCD2_LOGIC", "Expression", "EMAIL") +
        conn("SQ_CUSTOMER_UPDATES", "Source Qualifier", "CREDIT_LIMIT", "EXP_SCD2_LOGIC", "Expression", "CREDIT_LIMIT") +
        conn("SQ_CUSTOMER_UPDATES", "Source Qualifier", "SEGMENT", "EXP_SCD2_LOGIC", "Expression", "SEGMENT") +
        conn("EXP_SCD2_LOGIC", "Expression", "DD_UPDATE_FLAG", "UPD_SCD2_STRATEGY", "Update Strategy", "DD_UPDATE_FLAG") +
        conn("EXP_SCD2_LOGIC", "Expression", "CUSTOMER_ID", "UPD_SCD2_STRATEGY", "Update Strategy", "CUSTOMER_ID") +
        conn("EXP_SCD2_LOGIC", "Expression", "CUSTOMER_NAME", "UPD_SCD2_STRATEGY", "Update Strategy", "CUSTOMER_NAME") +
        conn("EXP_SCD2_LOGIC", "Expression", "EMAIL", "UPD_SCD2_STRATEGY", "Update Strategy", "EMAIL") +
        conn("EXP_SCD2_LOGIC", "Expression", "CREDIT_LIMIT", "UPD_SCD2_STRATEGY", "Update Strategy", "CREDIT_LIMIT") +
        conn("EXP_SCD2_LOGIC", "Expression", "SEGMENT", "UPD_SCD2_STRATEGY", "Update Strategy", "SEGMENT") +
        conn("EXP_SCD2_LOGIC", "Expression", "EFF_START_DATE", "UPD_SCD2_STRATEGY", "Update Strategy", "EFF_START_DATE") +
        conn("EXP_SCD2_LOGIC", "Expression", "EFF_END_DATE", "UPD_SCD2_STRATEGY", "Update Strategy", "EFF_END_DATE") +
        conn("EXP_SCD2_LOGIC", "Expression", "IS_CURRENT", "UPD_SCD2_STRATEGY", "Update Strategy", "IS_CURRENT") +
        conn("EXP_SCD2_LOGIC", "Expression", "LOAD_DATE", "UPD_SCD2_STRATEGY", "Update Strategy", "LOAD_DATE") +
        conn("SEQ_SURROGATE_KEY", "Sequence Generator", "NEXTVAL", "DIM_CUSTOMER_HIST", "Target Definition", "CUSTOMER_HIST_KEY") +
        conn("UPD_SCD2_STRATEGY", "Update Strategy", "CUSTOMER_ID", "DIM_CUSTOMER_HIST", "Target Definition", "CUSTOMER_ID") +
        conn("UPD_SCD2_STRATEGY", "Update Strategy", "CUSTOMER_NAME", "DIM_CUSTOMER_HIST", "Target Definition", "CUSTOMER_NAME") +
        conn("UPD_SCD2_STRATEGY", "Update Strategy", "EMAIL", "DIM_CUSTOMER_HIST", "Target Definition", "EMAIL") +
        conn("UPD_SCD2_STRATEGY", "Update Strategy", "CREDIT_LIMIT", "DIM_CUSTOMER_HIST", "Target Definition", "CREDIT_LIMIT") +
        conn("UPD_SCD2_STRATEGY", "Update Strategy", "SEGMENT", "DIM_CUSTOMER_HIST", "Target Definition", "SEGMENT") +
        conn("UPD_SCD2_STRATEGY", "Update Strategy", "EFF_START_DATE", "DIM_CUSTOMER_HIST", "Target Definition", "EFF_START_DATE") +
        conn("UPD_SCD2_STRATEGY", "Update Strategy", "EFF_END_DATE", "DIM_CUSTOMER_HIST", "Target Definition", "EFF_END_DATE") +
        conn("UPD_SCD2_STRATEGY", "Update Strategy", "IS_CURRENT", "DIM_CUSTOMER_HIST", "Target Definition", "IS_CURRENT") +
        conn("UPD_SCD2_STRATEGY", "Update Strategy", "LOAD_DATE", "DIM_CUSTOMER_HIST", "Target Definition", "LOAD_DATE")
    )
    content = (
        source("SRC_CUSTOMER_UPDATES", fields_xml=src_fields) +
        target("DIM_CUSTOMER_HIST", fields_xml=tgt_fields) +
        sq("SQ_CUSTOMER_UPDATES", "SRC_CUSTOMER_UPDATES", sq_ports) +
        lkp("LKP_EXISTING_CUSTOMER", "DIM_CUSTOMER_HIST",
            lkp_ports, "DIM_CUSTOMER_HIST.CUSTOMER_ID = IN_CUSTOMER_ID AND IS_CURRENT = 'Y'") +
        exp("EXP_SCD2_LOGIC", exp_ports, "SCD2 change detection and effective date logic") +
        upd_strategy("UPD_SCD2_STRATEGY", upd_ports) +
        seq_gen("SEQ_SURROGATE_KEY") +
        mapping_elem("m_dim_customer_scd2",
                     "HIGH complexity SCD Type 2 — customer history with effective dating",
                     connectors, ["DIM_CUSTOMER_HIST"])
    )
    return wrap(content)


# ===========================================================================
# MAPPING 8 — m_dim_account_scd2  (HIGH — SCD2, groups with #7)
# ===========================================================================

def make_m_dim_account_scd2():
    src_fields = (
        src_field("ACCOUNT_ID", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("ACCOUNT_NAME", "varchar2", 200) +
        src_field("ACCOUNT_TYPE", "varchar2", 50) +
        src_field("CREDIT_RATING", "varchar2", 10) +
        src_field("ANNUAL_REVENUE", "decimal", 16, 2) +
        src_field("LAST_MODIFIED", "date", 29, 9)
    )
    tgt_fields = (
        tgt_field("ACCOUNT_HIST_KEY", "number", 15, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("ACCOUNT_ID", "number", 10, 0, "NOTNULL", "BUSINESS KEY") +
        tgt_field("ACCOUNT_NAME", "varchar2", 200) +
        tgt_field("ACCOUNT_TYPE", "varchar2", 50) +
        tgt_field("CREDIT_RATING", "varchar2", 10) +
        tgt_field("ANNUAL_REVENUE", "decimal", 16, 2) +
        tgt_field("VALID_FROM", "date", 29, 9) +
        tgt_field("VALID_TO", "date", 29, 9) +
        tgt_field("CURRENT_FLAG", "varchar2", 1) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    sq_ports = (
        port("ACCOUNT_ID", "number", 10, 0, "OUTPUT") +
        port("ACCOUNT_NAME", "varchar2", 200, 0, "OUTPUT") +
        port("ACCOUNT_TYPE", "varchar2", 50, 0, "OUTPUT") +
        port("CREDIT_RATING", "varchar2", 10, 0, "OUTPUT") +
        port("ANNUAL_REVENUE", "decimal", 16, 2, "OUTPUT") +
        port("LAST_MODIFIED", "date", 29, 9, "OUTPUT")
    )
    lkp_ports = (
        port("IN_ACCOUNT_ID", "number", 10, 0, "INPUT") +
        port("OUT_ACCOUNT_HIST_KEY", "number", 15, 0, "OUTPUT") +
        port("OUT_VALID_FROM", "date", 29, 9, "OUTPUT") +
        port("OUT_CURRENT_FLAG", "varchar2", 1, 0, "OUTPUT") +
        port("LKP_ACCOUNT_ID", "number", 10, 0, "INPUT")
    )
    exp_ports = (
        port("ACCOUNT_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("ACCOUNT_NAME", "varchar2", 200, 0, "INPUT/OUTPUT") +
        port("ACCOUNT_TYPE", "varchar2", 50, 0, "INPUT/OUTPUT") +
        port("CREDIT_RATING", "varchar2", 10, 0, "INPUT/OUTPUT") +
        port("ANNUAL_REVENUE", "decimal", 16, 2, "INPUT/OUTPUT") +
        port("EXISTING_KEY", "number", 15, 0, "INPUT") +
        port("VALID_FROM", "date", 29, 9, "OUTPUT", expr="SYSDATE") +
        port("VALID_TO", "date", 29, 9, "OUTPUT",
             expr="IIF(ISNULL(EXISTING_KEY), TO_DATE('9999-12-31','YYYY-MM-DD'), SYSDATE - 1/86400)") +
        port("CURRENT_FLAG", "varchar2", 1, 0, "OUTPUT",
             expr="IIF(ISNULL(EXISTING_KEY),'Y','N')") +
        port("DD_UPDATE_FLAG", "number", 1, 0, "OUTPUT",
             expr="IIF(ISNULL(EXISTING_KEY), DD_INSERT, DD_UPDATE)") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    upd_ports = (
        port("ACCOUNT_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("ACCOUNT_NAME", "varchar2", 200, 0, "INPUT/OUTPUT") +
        port("ACCOUNT_TYPE", "varchar2", 50, 0, "INPUT/OUTPUT") +
        port("CREDIT_RATING", "varchar2", 10, 0, "INPUT/OUTPUT") +
        port("ANNUAL_REVENUE", "decimal", 16, 2, "INPUT/OUTPUT") +
        port("VALID_FROM", "date", 29, 9, "INPUT/OUTPUT") +
        port("VALID_TO", "date", 29, 9, "INPUT/OUTPUT") +
        port("CURRENT_FLAG", "varchar2", 1, 0, "INPUT/OUTPUT") +
        port("DD_UPDATE_FLAG", "number", 1, 0, "INPUT") +
        port("LOAD_DATE", "date", 29, 9, "INPUT/OUTPUT")
    )
    connectors = (
        conn("SRC_ACCOUNT_UPDATES", "Source Definition", "ACCOUNT_ID", "SQ_ACCOUNT_UPDATES", "Source Qualifier", "ACCOUNT_ID") +
        conn("SRC_ACCOUNT_UPDATES", "Source Definition", "ACCOUNT_NAME", "SQ_ACCOUNT_UPDATES", "Source Qualifier", "ACCOUNT_NAME") +
        conn("SRC_ACCOUNT_UPDATES", "Source Definition", "ACCOUNT_TYPE", "SQ_ACCOUNT_UPDATES", "Source Qualifier", "ACCOUNT_TYPE") +
        conn("SRC_ACCOUNT_UPDATES", "Source Definition", "CREDIT_RATING", "SQ_ACCOUNT_UPDATES", "Source Qualifier", "CREDIT_RATING") +
        conn("SRC_ACCOUNT_UPDATES", "Source Definition", "ANNUAL_REVENUE", "SQ_ACCOUNT_UPDATES", "Source Qualifier", "ANNUAL_REVENUE") +
        conn("SRC_ACCOUNT_UPDATES", "Source Definition", "LAST_MODIFIED", "SQ_ACCOUNT_UPDATES", "Source Qualifier", "LAST_MODIFIED") +
        conn("SQ_ACCOUNT_UPDATES", "Source Qualifier", "ACCOUNT_ID", "LKP_EXISTING_ACCOUNT", "Lookup Procedure", "IN_ACCOUNT_ID") +
        conn("LKP_EXISTING_ACCOUNT", "Lookup Procedure", "OUT_ACCOUNT_HIST_KEY", "EXP_SCD2_ACCOUNT", "Expression", "EXISTING_KEY") +
        conn("SQ_ACCOUNT_UPDATES", "Source Qualifier", "ACCOUNT_ID", "EXP_SCD2_ACCOUNT", "Expression", "ACCOUNT_ID") +
        conn("SQ_ACCOUNT_UPDATES", "Source Qualifier", "ACCOUNT_NAME", "EXP_SCD2_ACCOUNT", "Expression", "ACCOUNT_NAME") +
        conn("SQ_ACCOUNT_UPDATES", "Source Qualifier", "ACCOUNT_TYPE", "EXP_SCD2_ACCOUNT", "Expression", "ACCOUNT_TYPE") +
        conn("SQ_ACCOUNT_UPDATES", "Source Qualifier", "CREDIT_RATING", "EXP_SCD2_ACCOUNT", "Expression", "CREDIT_RATING") +
        conn("SQ_ACCOUNT_UPDATES", "Source Qualifier", "ANNUAL_REVENUE", "EXP_SCD2_ACCOUNT", "Expression", "ANNUAL_REVENUE") +
        conn("EXP_SCD2_ACCOUNT", "Expression", "DD_UPDATE_FLAG", "UPD_SCD2_ACCOUNT", "Update Strategy", "DD_UPDATE_FLAG") +
        conn("EXP_SCD2_ACCOUNT", "Expression", "ACCOUNT_ID", "UPD_SCD2_ACCOUNT", "Update Strategy", "ACCOUNT_ID") +
        conn("EXP_SCD2_ACCOUNT", "Expression", "ACCOUNT_NAME", "UPD_SCD2_ACCOUNT", "Update Strategy", "ACCOUNT_NAME") +
        conn("EXP_SCD2_ACCOUNT", "Expression", "ACCOUNT_TYPE", "UPD_SCD2_ACCOUNT", "Update Strategy", "ACCOUNT_TYPE") +
        conn("EXP_SCD2_ACCOUNT", "Expression", "CREDIT_RATING", "UPD_SCD2_ACCOUNT", "Update Strategy", "CREDIT_RATING") +
        conn("EXP_SCD2_ACCOUNT", "Expression", "ANNUAL_REVENUE", "UPD_SCD2_ACCOUNT", "Update Strategy", "ANNUAL_REVENUE") +
        conn("EXP_SCD2_ACCOUNT", "Expression", "VALID_FROM", "UPD_SCD2_ACCOUNT", "Update Strategy", "VALID_FROM") +
        conn("EXP_SCD2_ACCOUNT", "Expression", "VALID_TO", "UPD_SCD2_ACCOUNT", "Update Strategy", "VALID_TO") +
        conn("EXP_SCD2_ACCOUNT", "Expression", "CURRENT_FLAG", "UPD_SCD2_ACCOUNT", "Update Strategy", "CURRENT_FLAG") +
        conn("EXP_SCD2_ACCOUNT", "Expression", "LOAD_DATE", "UPD_SCD2_ACCOUNT", "Update Strategy", "LOAD_DATE") +
        conn("SEQ_ACCOUNT_KEY", "Sequence Generator", "NEXTVAL", "DIM_ACCOUNT_HIST", "Target Definition", "ACCOUNT_HIST_KEY") +
        conn("UPD_SCD2_ACCOUNT", "Update Strategy", "ACCOUNT_ID", "DIM_ACCOUNT_HIST", "Target Definition", "ACCOUNT_ID") +
        conn("UPD_SCD2_ACCOUNT", "Update Strategy", "ACCOUNT_NAME", "DIM_ACCOUNT_HIST", "Target Definition", "ACCOUNT_NAME") +
        conn("UPD_SCD2_ACCOUNT", "Update Strategy", "ACCOUNT_TYPE", "DIM_ACCOUNT_HIST", "Target Definition", "ACCOUNT_TYPE") +
        conn("UPD_SCD2_ACCOUNT", "Update Strategy", "CREDIT_RATING", "DIM_ACCOUNT_HIST", "Target Definition", "CREDIT_RATING") +
        conn("UPD_SCD2_ACCOUNT", "Update Strategy", "ANNUAL_REVENUE", "DIM_ACCOUNT_HIST", "Target Definition", "ANNUAL_REVENUE") +
        conn("UPD_SCD2_ACCOUNT", "Update Strategy", "VALID_FROM", "DIM_ACCOUNT_HIST", "Target Definition", "VALID_FROM") +
        conn("UPD_SCD2_ACCOUNT", "Update Strategy", "VALID_TO", "DIM_ACCOUNT_HIST", "Target Definition", "VALID_TO") +
        conn("UPD_SCD2_ACCOUNT", "Update Strategy", "CURRENT_FLAG", "DIM_ACCOUNT_HIST", "Target Definition", "CURRENT_FLAG") +
        conn("UPD_SCD2_ACCOUNT", "Update Strategy", "LOAD_DATE", "DIM_ACCOUNT_HIST", "Target Definition", "LOAD_DATE")
    )
    content = (
        source("SRC_ACCOUNT_UPDATES", fields_xml=src_fields) +
        target("DIM_ACCOUNT_HIST", fields_xml=tgt_fields) +
        sq("SQ_ACCOUNT_UPDATES", "SRC_ACCOUNT_UPDATES", sq_ports) +
        lkp("LKP_EXISTING_ACCOUNT", "DIM_ACCOUNT_HIST",
            lkp_ports, "DIM_ACCOUNT_HIST.ACCOUNT_ID = IN_ACCOUNT_ID AND CURRENT_FLAG = 'Y'") +
        exp("EXP_SCD2_ACCOUNT", exp_ports, "SCD2 account — VALID_FROM/VALID_TO/CURRENT_FLAG logic") +
        upd_strategy("UPD_SCD2_ACCOUNT", upd_ports) +
        seq_gen("SEQ_ACCOUNT_KEY") +
        mapping_elem("m_dim_account_scd2",
                     "HIGH complexity SCD Type 2 — account history with VALID_FROM/VALID_TO",
                     connectors, ["DIM_ACCOUNT_HIST"])
    )
    return wrap(content)


# ===========================================================================
# MAPPING 9 — m_fraud_detection  (HIGH — multi-source join + lookup chain)
# ===========================================================================

def make_m_fraud_detection():
    src_trans_fields = (
        src_field("TXN_ID", "number", 15, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("ACCOUNT_ID", "number", 10, 0) +
        src_field("TXN_DATE", "date", 29, 9) +
        src_field("AMOUNT", "decimal", 16, 2) +
        src_field("MERCHANT_ID", "number", 10, 0) +
        src_field("COUNTRY_CODE", "varchar2", 3) +
        src_field("TXN_TYPE", "varchar2", 20)
    )
    src_profile_fields = (
        src_field("ACCOUNT_ID", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("AVG_TXN_AMOUNT", "decimal", 14, 2) +
        src_field("MONTHLY_TXN_COUNT", "number", 6, 0) +
        src_field("RISK_SCORE", "decimal", 5, 2) +
        src_field("HOME_COUNTRY", "varchar2", 3)
    )
    tgt_fields = (
        tgt_field("ALERT_ID", "number", 15, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("TXN_ID", "number", 15, 0) +
        tgt_field("ACCOUNT_ID", "number", 10, 0) +
        tgt_field("FRAUD_SCORE", "decimal", 7, 4) +
        tgt_field("ALERT_REASON", "varchar2", 500) +
        tgt_field("RISK_TIER", "varchar2", 10) +
        tgt_field("ALERT_DATE", "date", 29, 9) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    sq_trans_ports = (
        port("TXN_ID", "number", 15, 0, "OUTPUT") +
        port("ACCOUNT_ID", "number", 10, 0, "OUTPUT") +
        port("TXN_DATE", "date", 29, 9, "OUTPUT") +
        port("AMOUNT", "decimal", 16, 2, "OUTPUT") +
        port("MERCHANT_ID", "number", 10, 0, "OUTPUT") +
        port("COUNTRY_CODE", "varchar2", 3, 0, "OUTPUT") +
        port("TXN_TYPE", "varchar2", 20, 0, "OUTPUT")
    )
    sq_profile_ports = (
        port("ACCOUNT_ID", "number", 10, 0, "OUTPUT") +
        port("AVG_TXN_AMOUNT", "decimal", 14, 2, "OUTPUT") +
        port("MONTHLY_TXN_COUNT", "number", 6, 0, "OUTPUT") +
        port("RISK_SCORE", "decimal", 5, 2, "OUTPUT") +
        port("HOME_COUNTRY", "varchar2", 3, 0, "OUTPUT")
    )
    jnr_ports = (
        port("TXN_ID", "number", 15, 0, "INPUT/OUTPUT") +
        port("ACCOUNT_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("AMOUNT", "decimal", 16, 2, "INPUT/OUTPUT") +
        port("COUNTRY_CODE", "varchar2", 3, 0, "INPUT/OUTPUT") +
        port("TXN_TYPE", "varchar2", 20, 0, "INPUT/OUTPUT") +
        port("AVG_TXN_AMOUNT", "decimal", 14, 2, "INPUT/OUTPUT") +
        port("RISK_SCORE", "decimal", 5, 2, "INPUT/OUTPUT") +
        port("HOME_COUNTRY", "varchar2", 3, 0, "INPUT/OUTPUT")
    )
    lkp_risk_ports = (
        port("IN_TXN_TYPE", "varchar2", 20, 0, "INPUT") +
        port("OUT_RISK_WEIGHT", "decimal", 5, 2, "OUTPUT") +
        port("OUT_RISK_CATEGORY", "varchar2", 50, 0, "OUTPUT") +
        port("LKP_TXN_TYPE", "varchar2", 20, 0, "INPUT")
    )
    lkp_country_ports = (
        port("IN_COUNTRY_CODE", "varchar2", 3, 0, "INPUT") +
        port("OUT_COUNTRY_RISK", "decimal", 5, 2, "OUTPUT") +
        port("OUT_SANCTIONS_FLAG", "varchar2", 1, 0, "OUTPUT") +
        port("LKP_COUNTRY_CODE", "varchar2", 3, 0, "INPUT")
    )
    exp_ports = (
        port("TXN_ID", "number", 15, 0, "INPUT/OUTPUT") +
        port("ACCOUNT_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("AMOUNT", "decimal", 16, 2, "INPUT/OUTPUT") +
        port("RISK_SCORE", "decimal", 5, 2, "INPUT/OUTPUT") +
        port("RISK_WEIGHT", "decimal", 5, 2, "INPUT") +
        port("COUNTRY_RISK", "decimal", 5, 2, "INPUT") +
        port("SANCTIONS_FLAG", "varchar2", 1, 0, "INPUT") +
        port("HOME_COUNTRY", "varchar2", 3, 0, "INPUT") +
        port("COUNTRY_CODE", "varchar2", 3, 0, "INPUT") +
        port("FRAUD_SCORE", "decimal", 7, 4, "OUTPUT",
             expr="RISK_SCORE * RISK_WEIGHT * (1 + COUNTRY_RISK) * IIF(SANCTIONS_FLAG='Y',3,1)") +
        port("ALERT_REASON", "varchar2", 500, 0, "OUTPUT",
             expr="IIF(SANCTIONS_FLAG='Y','SANCTIONS MATCH: '||COUNTRY_CODE||'; ','')||IIF(AMOUNT > AVG_TXN_AMOUNT * 5,'AMOUNT SPIKE; ','')||IIF(HOME_COUNTRY != COUNTRY_CODE,'FOREIGN TXN; ','')") +
        port("RISK_TIER", "varchar2", 10, 0, "OUTPUT",
             expr="IIF(FRAUD_SCORE >= 0.8,'CRITICAL',IIF(FRAUD_SCORE >= 0.5,'HIGH',IIF(FRAUD_SCORE >= 0.2,'MEDIUM','LOW')))") +
        port("ALERT_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    connectors = (
        conn("SRC_TRANSACTIONS", "Source Definition", "TXN_ID", "SQ_TRANSACTIONS", "Source Qualifier", "TXN_ID") +
        conn("SRC_TRANSACTIONS", "Source Definition", "ACCOUNT_ID", "SQ_TRANSACTIONS", "Source Qualifier", "ACCOUNT_ID") +
        conn("SRC_TRANSACTIONS", "Source Definition", "TXN_DATE", "SQ_TRANSACTIONS", "Source Qualifier", "TXN_DATE") +
        conn("SRC_TRANSACTIONS", "Source Definition", "AMOUNT", "SQ_TRANSACTIONS", "Source Qualifier", "AMOUNT") +
        conn("SRC_TRANSACTIONS", "Source Definition", "MERCHANT_ID", "SQ_TRANSACTIONS", "Source Qualifier", "MERCHANT_ID") +
        conn("SRC_TRANSACTIONS", "Source Definition", "COUNTRY_CODE", "SQ_TRANSACTIONS", "Source Qualifier", "COUNTRY_CODE") +
        conn("SRC_TRANSACTIONS", "Source Definition", "TXN_TYPE", "SQ_TRANSACTIONS", "Source Qualifier", "TXN_TYPE") +
        conn("SRC_CUSTOMER_PROFILE", "Source Definition", "ACCOUNT_ID", "SQ_CUSTOMER_PROFILE", "Source Qualifier", "ACCOUNT_ID") +
        conn("SRC_CUSTOMER_PROFILE", "Source Definition", "AVG_TXN_AMOUNT", "SQ_CUSTOMER_PROFILE", "Source Qualifier", "AVG_TXN_AMOUNT") +
        conn("SRC_CUSTOMER_PROFILE", "Source Definition", "RISK_SCORE", "SQ_CUSTOMER_PROFILE", "Source Qualifier", "RISK_SCORE") +
        conn("SRC_CUSTOMER_PROFILE", "Source Definition", "HOME_COUNTRY", "SQ_CUSTOMER_PROFILE", "Source Qualifier", "HOME_COUNTRY") +
        conn("SQ_TRANSACTIONS", "Source Qualifier", "TXN_ID", "JNR_TXN_PROFILE", "Joiner", "TXN_ID") +
        conn("SQ_TRANSACTIONS", "Source Qualifier", "ACCOUNT_ID", "JNR_TXN_PROFILE", "Joiner", "ACCOUNT_ID") +
        conn("SQ_TRANSACTIONS", "Source Qualifier", "AMOUNT", "JNR_TXN_PROFILE", "Joiner", "AMOUNT") +
        conn("SQ_TRANSACTIONS", "Source Qualifier", "COUNTRY_CODE", "JNR_TXN_PROFILE", "Joiner", "COUNTRY_CODE") +
        conn("SQ_TRANSACTIONS", "Source Qualifier", "TXN_TYPE", "JNR_TXN_PROFILE", "Joiner", "TXN_TYPE") +
        conn("SQ_CUSTOMER_PROFILE", "Source Qualifier", "AVG_TXN_AMOUNT", "JNR_TXN_PROFILE", "Joiner", "AVG_TXN_AMOUNT") +
        conn("SQ_CUSTOMER_PROFILE", "Source Qualifier", "RISK_SCORE", "JNR_TXN_PROFILE", "Joiner", "RISK_SCORE") +
        conn("SQ_CUSTOMER_PROFILE", "Source Qualifier", "HOME_COUNTRY", "JNR_TXN_PROFILE", "Joiner", "HOME_COUNTRY") +
        conn("JNR_TXN_PROFILE", "Joiner", "TXN_TYPE", "LKP_RISK_RULES", "Lookup Procedure", "IN_TXN_TYPE") +
        conn("JNR_TXN_PROFILE", "Joiner", "COUNTRY_CODE", "LKP_COUNTRY_RISK", "Lookup Procedure", "IN_COUNTRY_CODE") +
        conn("LKP_RISK_RULES", "Lookup Procedure", "OUT_RISK_WEIGHT", "EXP_FRAUD_SCORE", "Expression", "RISK_WEIGHT") +
        conn("LKP_COUNTRY_RISK", "Lookup Procedure", "OUT_COUNTRY_RISK", "EXP_FRAUD_SCORE", "Expression", "COUNTRY_RISK") +
        conn("LKP_COUNTRY_RISK", "Lookup Procedure", "OUT_SANCTIONS_FLAG", "EXP_FRAUD_SCORE", "Expression", "SANCTIONS_FLAG") +
        conn("JNR_TXN_PROFILE", "Joiner", "TXN_ID", "EXP_FRAUD_SCORE", "Expression", "TXN_ID") +
        conn("JNR_TXN_PROFILE", "Joiner", "ACCOUNT_ID", "EXP_FRAUD_SCORE", "Expression", "ACCOUNT_ID") +
        conn("JNR_TXN_PROFILE", "Joiner", "AMOUNT", "EXP_FRAUD_SCORE", "Expression", "AMOUNT") +
        conn("JNR_TXN_PROFILE", "Joiner", "RISK_SCORE", "EXP_FRAUD_SCORE", "Expression", "RISK_SCORE") +
        conn("JNR_TXN_PROFILE", "Joiner", "HOME_COUNTRY", "EXP_FRAUD_SCORE", "Expression", "HOME_COUNTRY") +
        conn("JNR_TXN_PROFILE", "Joiner", "COUNTRY_CODE", "EXP_FRAUD_SCORE", "Expression", "COUNTRY_CODE") +
        conn("EXP_FRAUD_SCORE", "Expression", "TXN_ID", "FACT_FRAUD_ALERTS", "Target Definition", "TXN_ID") +
        conn("EXP_FRAUD_SCORE", "Expression", "ACCOUNT_ID", "FACT_FRAUD_ALERTS", "Target Definition", "ACCOUNT_ID") +
        conn("EXP_FRAUD_SCORE", "Expression", "FRAUD_SCORE", "FACT_FRAUD_ALERTS", "Target Definition", "FRAUD_SCORE") +
        conn("EXP_FRAUD_SCORE", "Expression", "ALERT_REASON", "FACT_FRAUD_ALERTS", "Target Definition", "ALERT_REASON") +
        conn("EXP_FRAUD_SCORE", "Expression", "RISK_TIER", "FACT_FRAUD_ALERTS", "Target Definition", "RISK_TIER") +
        conn("EXP_FRAUD_SCORE", "Expression", "ALERT_DATE", "FACT_FRAUD_ALERTS", "Target Definition", "ALERT_DATE") +
        conn("EXP_FRAUD_SCORE", "Expression", "LOAD_DATE", "FACT_FRAUD_ALERTS", "Target Definition", "LOAD_DATE")
    )
    content = (
        source("SRC_TRANSACTIONS", fields_xml=src_trans_fields) +
        source("SRC_CUSTOMER_PROFILE", fields_xml=src_profile_fields) +
        target("FACT_FRAUD_ALERTS", fields_xml=tgt_fields) +
        sq("SQ_TRANSACTIONS", "SRC_TRANSACTIONS", sq_trans_ports) +
        sq("SQ_CUSTOMER_PROFILE", "SRC_CUSTOMER_PROFILE", sq_profile_ports) +
        joiner("JNR_TXN_PROFILE", "SRC_CUSTOMER_PROFILE", "SRC_TRANSACTIONS", jnr_ports,
               "SQ_TRANSACTIONS.ACCOUNT_ID = SQ_CUSTOMER_PROFILE.ACCOUNT_ID") +
        lkp("LKP_RISK_RULES", "REF_TXN_RISK_RULES", lkp_risk_ports, "REF_TXN_RISK_RULES.TXN_TYPE = IN_TXN_TYPE") +
        lkp("LKP_COUNTRY_RISK", "REF_COUNTRY_RISK", lkp_country_ports, "REF_COUNTRY_RISK.COUNTRY_CODE = IN_COUNTRY_CODE") +
        exp("EXP_FRAUD_SCORE", exp_ports, "Multi-factor fraud scoring — amount spike, sanctions, foreign transaction") +
        mapping_elem("m_fraud_detection",
                     "HIGH complexity — multi-source join, lookup chain, composite fraud score",
                     connectors, ["FACT_FRAUD_ALERTS"])
    )
    return wrap(content)


# ===========================================================================
# MAPPING 10 — m_regulatory_capital  (HIGH — complex SQL + custom transformation)
# ===========================================================================

def make_m_regulatory_capital():
    src_pos_fields = (
        src_field("POSITION_ID", "number", 15, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("ACCOUNT_ID", "number", 10, 0) +
        src_field("INSTRUMENT_ID", "number", 10, 0) +
        src_field("NOTIONAL_AMOUNT", "decimal", 18, 2) +
        src_field("ASSET_CLASS", "varchar2", 50) +
        src_field("MATURITY_DATE", "date", 29, 9) +
        src_field("TRADE_DATE", "date", 29, 9)
    )
    src_market_fields = (
        src_field("INSTRUMENT_ID", "number", 10, 0, "NOTNULL", "PRIMARY KEY") +
        src_field("CURRENT_PRICE", "decimal", 14, 6) +
        src_field("VOLATILITY_30D", "decimal", 8, 6) +
        src_field("BETA", "decimal", 6, 4) +
        src_field("PRICE_DATE", "date", 29, 9)
    )
    tgt_fields = (
        tgt_field("CAPITAL_CALC_ID", "number", 15, 0, "NOTNULL", "PRIMARY KEY") +
        tgt_field("POSITION_ID", "number", 15, 0) +
        tgt_field("ACCOUNT_ID", "number", 10, 0) +
        tgt_field("MARKET_VALUE", "decimal", 18, 2) +
        tgt_field("RISK_WEIGHTED_ASSET", "decimal", 18, 2) +
        tgt_field("CAPITAL_REQUIREMENT", "decimal", 16, 2) +
        tgt_field("STRESS_CAPITAL", "decimal", 16, 2) +
        tgt_field("CALC_DATE", "date", 29, 9) +
        tgt_field("LOAD_DATE", "date", 29, 9)
    )
    complex_sql = (
        "SELECT p.POSITION_ID, p.ACCOUNT_ID, p.INSTRUMENT_ID, p.NOTIONAL_AMOUNT, "
        "p.ASSET_CLASS, p.MATURITY_DATE, "
        "m.CURRENT_PRICE, m.VOLATILITY_30D, m.BETA, "
        "rw.RISK_WEIGHT_PCT, rw.ASSET_CLASS_BUCKET "
        "FROM POSITIONS p "
        "INNER JOIN MARKET_DATA m ON p.INSTRUMENT_ID = m.INSTRUMENT_ID "
        "INNER JOIN REF_RISK_WEIGHTS rw ON p.ASSET_CLASS = rw.ASSET_CLASS "
        "LEFT JOIN NETTING_SETS ns ON p.ACCOUNT_ID = ns.ACCOUNT_ID "
        "WHERE p.TRADE_DATE <= TRUNC(SYSDATE) "
        "AND m.PRICE_DATE = TRUNC(SYSDATE) "
        "AND p.MATURITY_DATE > TRUNC(SYSDATE)"
    )
    sq_ports = (
        port("POSITION_ID", "number", 15, 0, "OUTPUT") +
        port("ACCOUNT_ID", "number", 10, 0, "OUTPUT") +
        port("INSTRUMENT_ID", "number", 10, 0, "OUTPUT") +
        port("NOTIONAL_AMOUNT", "decimal", 18, 2, "OUTPUT") +
        port("ASSET_CLASS", "varchar2", 50, 0, "OUTPUT") +
        port("CURRENT_PRICE", "decimal", 14, 6, "OUTPUT") +
        port("VOLATILITY_30D", "decimal", 8, 6, "OUTPUT") +
        port("BETA", "decimal", 6, 4, "OUTPUT") +
        port("RISK_WEIGHT_PCT", "decimal", 6, 4, "OUTPUT")
    )
    cust_ports = (
        port("POSITION_ID", "number", 15, 0, "INPUT/OUTPUT") +
        port("ACCOUNT_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("NOTIONAL_AMOUNT", "decimal", 18, 2, "INPUT") +
        port("CURRENT_PRICE", "decimal", 14, 6, "INPUT") +
        port("VOLATILITY_30D", "decimal", 8, 6, "INPUT") +
        port("BETA", "decimal", 6, 4, "INPUT") +
        port("RISK_WEIGHT_PCT", "decimal", 6, 4, "INPUT") +
        port("MARKET_VALUE", "decimal", 18, 2, "OUTPUT") +
        port("RISK_WEIGHTED_ASSET", "decimal", 18, 2, "OUTPUT") +
        port("CAPITAL_REQUIREMENT", "decimal", 16, 2, "OUTPUT") +
        port("STRESS_CAPITAL", "decimal", 16, 2, "OUTPUT")
    )
    exp_ports = (
        port("POSITION_ID", "number", 15, 0, "INPUT/OUTPUT") +
        port("ACCOUNT_ID", "number", 10, 0, "INPUT/OUTPUT") +
        port("MARKET_VALUE", "decimal", 18, 2, "INPUT/OUTPUT") +
        port("RISK_WEIGHTED_ASSET", "decimal", 18, 2, "INPUT/OUTPUT") +
        port("CAPITAL_REQUIREMENT", "decimal", 16, 2, "INPUT/OUTPUT") +
        port("STRESS_CAPITAL", "decimal", 16, 2, "INPUT/OUTPUT") +
        port("CALC_DATE", "date", 29, 9, "OUTPUT", expr="TRUNC(SYSDATE)") +
        port("LOAD_DATE", "date", 29, 9, "OUTPUT", expr="SYSDATE")
    )
    connectors = (
        conn("SRC_POSITIONS", "Source Definition", "POSITION_ID", "SQ_POSITIONS_MARKET", "Source Qualifier", "POSITION_ID") +
        conn("SRC_POSITIONS", "Source Definition", "ACCOUNT_ID", "SQ_POSITIONS_MARKET", "Source Qualifier", "ACCOUNT_ID") +
        conn("SRC_POSITIONS", "Source Definition", "INSTRUMENT_ID", "SQ_POSITIONS_MARKET", "Source Qualifier", "INSTRUMENT_ID") +
        conn("SRC_POSITIONS", "Source Definition", "NOTIONAL_AMOUNT", "SQ_POSITIONS_MARKET", "Source Qualifier", "NOTIONAL_AMOUNT") +
        conn("SRC_POSITIONS", "Source Definition", "ASSET_CLASS", "SQ_POSITIONS_MARKET", "Source Qualifier", "ASSET_CLASS") +
        conn("SRC_MARKET_DATA", "Source Definition", "INSTRUMENT_ID", "SQ_POSITIONS_MARKET", "Source Qualifier", "INSTRUMENT_ID") +
        conn("SRC_MARKET_DATA", "Source Definition", "CURRENT_PRICE", "SQ_POSITIONS_MARKET", "Source Qualifier", "CURRENT_PRICE") +
        conn("SRC_MARKET_DATA", "Source Definition", "VOLATILITY_30D", "SQ_POSITIONS_MARKET", "Source Qualifier", "VOLATILITY_30D") +
        conn("SRC_MARKET_DATA", "Source Definition", "BETA", "SQ_POSITIONS_MARKET", "Source Qualifier", "BETA") +
        conn("SQ_POSITIONS_MARKET", "Source Qualifier", "POSITION_ID", "CUST_RISK_ENGINE", "Custom Transformation", "POSITION_ID") +
        conn("SQ_POSITIONS_MARKET", "Source Qualifier", "ACCOUNT_ID", "CUST_RISK_ENGINE", "Custom Transformation", "ACCOUNT_ID") +
        conn("SQ_POSITIONS_MARKET", "Source Qualifier", "NOTIONAL_AMOUNT", "CUST_RISK_ENGINE", "Custom Transformation", "NOTIONAL_AMOUNT") +
        conn("SQ_POSITIONS_MARKET", "Source Qualifier", "CURRENT_PRICE", "CUST_RISK_ENGINE", "Custom Transformation", "CURRENT_PRICE") +
        conn("SQ_POSITIONS_MARKET", "Source Qualifier", "VOLATILITY_30D", "CUST_RISK_ENGINE", "Custom Transformation", "VOLATILITY_30D") +
        conn("SQ_POSITIONS_MARKET", "Source Qualifier", "BETA", "CUST_RISK_ENGINE", "Custom Transformation", "BETA") +
        conn("SQ_POSITIONS_MARKET", "Source Qualifier", "RISK_WEIGHT_PCT", "CUST_RISK_ENGINE", "Custom Transformation", "RISK_WEIGHT_PCT") +
        conn("CUST_RISK_ENGINE", "Custom Transformation", "POSITION_ID", "EXP_FINAL_CALC", "Expression", "POSITION_ID") +
        conn("CUST_RISK_ENGINE", "Custom Transformation", "ACCOUNT_ID", "EXP_FINAL_CALC", "Expression", "ACCOUNT_ID") +
        conn("CUST_RISK_ENGINE", "Custom Transformation", "MARKET_VALUE", "EXP_FINAL_CALC", "Expression", "MARKET_VALUE") +
        conn("CUST_RISK_ENGINE", "Custom Transformation", "RISK_WEIGHTED_ASSET", "EXP_FINAL_CALC", "Expression", "RISK_WEIGHTED_ASSET") +
        conn("CUST_RISK_ENGINE", "Custom Transformation", "CAPITAL_REQUIREMENT", "EXP_FINAL_CALC", "Expression", "CAPITAL_REQUIREMENT") +
        conn("CUST_RISK_ENGINE", "Custom Transformation", "STRESS_CAPITAL", "EXP_FINAL_CALC", "Expression", "STRESS_CAPITAL") +
        conn("EXP_FINAL_CALC", "Expression", "POSITION_ID", "FACT_REGULATORY_CAPITAL", "Target Definition", "POSITION_ID") +
        conn("EXP_FINAL_CALC", "Expression", "ACCOUNT_ID", "FACT_REGULATORY_CAPITAL", "Target Definition", "ACCOUNT_ID") +
        conn("EXP_FINAL_CALC", "Expression", "MARKET_VALUE", "FACT_REGULATORY_CAPITAL", "Target Definition", "MARKET_VALUE") +
        conn("EXP_FINAL_CALC", "Expression", "RISK_WEIGHTED_ASSET", "FACT_REGULATORY_CAPITAL", "Target Definition", "RISK_WEIGHTED_ASSET") +
        conn("EXP_FINAL_CALC", "Expression", "CAPITAL_REQUIREMENT", "FACT_REGULATORY_CAPITAL", "Target Definition", "CAPITAL_REQUIREMENT") +
        conn("EXP_FINAL_CALC", "Expression", "STRESS_CAPITAL", "FACT_REGULATORY_CAPITAL", "Target Definition", "STRESS_CAPITAL") +
        conn("EXP_FINAL_CALC", "Expression", "CALC_DATE", "FACT_REGULATORY_CAPITAL", "Target Definition", "CALC_DATE") +
        conn("EXP_FINAL_CALC", "Expression", "LOAD_DATE", "FACT_REGULATORY_CAPITAL", "Target Definition", "LOAD_DATE")
    )
    content = (
        source("SRC_POSITIONS", fields_xml=src_pos_fields) +
        source("SRC_MARKET_DATA", fields_xml=src_market_fields) +
        target("FACT_REGULATORY_CAPITAL", fields_xml=tgt_fields) +
        sq("SQ_POSITIONS_MARKET", "SRC_POSITIONS", sq_ports, sql=complex_sql) +
        custom_tx("CUST_RISK_ENGINE", cust_ports) +
        exp("EXP_FINAL_CALC", exp_ports, "Add calculation date and load timestamp") +
        mapping_elem("m_regulatory_capital",
                     "HIGH complexity — complex SQL join, custom risk engine transformation, regulatory capital",
                     connectors, ["FACT_REGULATORY_CAPITAL"])
    )
    return wrap(content)


# ===========================================================================
# Workflow generators
# ===========================================================================

WORKFLOWS = {
    "wf_dim_product_load": ("s_m_dim_product_load", "m_dim_product_load",
                            "", "ANALYZE TABLE DIM_PRODUCT COMPUTE STATISTICS"),
    "wf_dim_customer_load": ("s_m_dim_customer_load", "m_dim_customer_load",
                              "", "ANALYZE TABLE DIM_CUSTOMER COMPUTE STATISTICS"),
    "wf_dim_date_load": ("s_m_dim_date_load", "m_dim_date_load",
                          "", "ANALYZE TABLE DIM_DATE COMPUTE STATISTICS"),
    "wf_fact_sales_daily": ("s_m_fact_sales_daily", "m_fact_sales_daily",
                             "TRUNCATE TABLE FACT_SALES_DAILY", "COMMIT"),
    "wf_agg_monthly_summary": ("s_m_agg_monthly_summary", "m_agg_monthly_summary",
                                "DELETE FROM AGG_MONTHLY_SALES WHERE MONTH_KEY = :MONTH_KEY", "COMMIT"),
    "wf_router_order_status": ("s_m_router_order_status", "m_router_order_status",
                                "", "", "Target", "5000"),
    "wf_dim_customer_scd2": ("s_m_dim_customer_scd2", "m_dim_customer_scd2",
                              "", "COMMIT"),
    "wf_dim_account_scd2": ("s_m_dim_account_scd2", "m_dim_account_scd2",
                             "", "COMMIT"),
    "wf_fraud_detection": ("s_m_fraud_detection", "m_fraud_detection",
                            "TRUNCATE TABLE FACT_FRAUD_ALERTS_STAGE", "COMMIT"),
    "wf_regulatory_capital": ("s_m_regulatory_capital", "m_regulatory_capital",
                               "TRUNCATE TABLE FACT_REGULATORY_CAPITAL_STAGE", "COMMIT"),
}


# ===========================================================================
# Main — build ZIP
# ===========================================================================

MAPPINGS = {
    "mappings/simple/m_dim_product_load.xml": make_m_dim_product_load,
    "mappings/simple/m_dim_customer_load.xml": make_m_dim_customer_load,
    "mappings/simple/m_dim_date_load.xml": make_m_dim_date_load,
    "mappings/medium/m_fact_sales_daily.xml": make_m_fact_sales_daily,
    "mappings/medium/m_agg_monthly_summary.xml": make_m_agg_monthly_summary,
    "mappings/medium/m_router_order_status.xml": make_m_router_order_status,
    "mappings/high/m_dim_customer_scd2.xml": make_m_dim_customer_scd2,
    "mappings/high/m_dim_account_scd2.xml": make_m_dim_account_scd2,
    "mappings/high/m_fraud_detection.xml": make_m_fraud_detection,
    "mappings/high/m_regulatory_capital.xml": make_m_regulatory_capital,
}


def main():
    print(f"Generating demo ZIP: {ZIP_PATH}")
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as zf:
        for zip_path, fn in MAPPINGS.items():
            xml = fn()
            zf.writestr(zip_path, xml)
            print(f"  + {zip_path}")

        for wf_name, args in WORKFLOWS.items():
            session_name, mapping_name = args[0], args[1]
            pre_sql = args[2] if len(args) > 2 else ""
            post_sql = args[3] if len(args) > 3 else ""
            commit_type = args[4] if len(args) > 4 else "Source"
            commit_interval = args[5] if len(args) > 5 else "10000"
            xml = workflow_xml(wf_name, session_name, mapping_name,
                               pre_sql, post_sql, commit_type, commit_interval)
            zf.writestr(f"workflows/{wf_name}.xml", xml)
            print(f"  + workflows/{wf_name}.xml")

    size_kb = ZIP_PATH.stat().st_size // 1024
    print(f"\nDone. {ZIP_PATH}  ({size_kb} KB)")
    print(f"Contents: {len(MAPPINGS)} mappings + {len(WORKFLOWS)} workflows")
    print("\nCoverage:")
    print("  SIMPLE  (3): m_dim_product_load, m_dim_customer_load, m_dim_date_load")
    print("  MEDIUM  (3): m_fact_sales_daily (SQL+LKP), m_agg_monthly_summary (AGG), m_router_order_status (RTR)")
    print("  HIGH    (4): m_dim_customer_scd2, m_dim_account_scd2 (SCD2×2), m_fraud_detection (multi-src), m_regulatory_capital (SQL+CUST)")


if __name__ == "__main__":
    main()
