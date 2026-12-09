"""投板签核（Tapeout Sign-off）。

把嘉立创EDA工程导出为"下单包"，再从 artwork（Gerber/钻孔）反推真实连通性，
与原理图/PCB 源网表做三源同构比对，并核对贴片旋转/极性、BOM/位号、钻孔/环宽等制造真值。

入口：python -m signoff --help
"""

__version__ = "0.10.0"