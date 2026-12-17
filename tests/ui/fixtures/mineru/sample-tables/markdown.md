# Design and build accessible PDF tables Sample tables

Table 1

| Column header (TH) | Column header (TH) | Column header (TH) |
| --- | --- | --- |
| Row header (TH) | Data cell (TD) | Data cell (TD) |
| Row header(TH) | Data cell (TD) | Data cell (TD) |

Table 2: example of footnotes referenced from within a table

<table><tbody><tr><td colspan="2">Expenditure by function £ million</td><td>2009/10</td><td>2010/11<sup>1</sup></td></tr><tr><td rowspan="3">Policy functions</td><td>Financial</td><td>22.5</td><td>30.57</td></tr><tr><td>Information <sup>2</sup></td><td>10.2</td><td>14.8</td></tr><tr><td>Contingency</td><td>2.6</td><td>1.2</td></tr><tr><td rowspan="4">Remunerated functions</td><td>Agency services <sup>3</sup></td><td>44.7</td><td>35.91</td></tr><tr><td>Payments</td><td>22.41</td><td>19.88</td></tr><tr><td>Banking</td><td>22.90</td><td>44.23</td></tr><tr><td>Other</td><td>12.69</td><td>10.32</td></tr></tbody></table>

(1) Provisional total as of publication date.

(2) Costs associated with on-going information programmes.

(3) From the management accounts, net of recoveries, including interest charges.

Table 3: "film credits" style layout

| Main character | Daniel Radcliffe |
| --- | --- |
| Sidekick 1 | Rupert Grint |
| Sidekick 2 | Emma Watson |
| Lovable ogre | Robbie Coltrane |
| Professor | Maggie Smith |
| Headmaster | Richard Harris |

Table 4: table 3 with column headers added

| Role | Actor |
| --- | --- |
| Main character | Daniel Radcliffe |
| Sidekick 1 | Rupert Grint |
| Sidekick 2 | Emma Watson |
| Lovable ogre | Robbie Coltrane |
| Professor | Maggie Smith |
| Headmaster | Richard Harris |

Table 5: year-end financial statement (£, thousands)

<table><tbody><tr><td></td><td>2010</td><td>2009</td><td>2008</td></tr><tr><td colspan="4">Non-current assets</td></tr><tr><td>Property</td><td>345</td><td>445</td><td>222</td></tr><tr><td>Investment</td><td>567</td><td>654</td><td>423</td></tr><tr><td>Intangibles</td><td>423</td><td>123</td><td>453</td></tr><tr><td colspan="4">Current assets</td></tr><tr><td>Trade and other receivables</td><td>435</td><td>634</td><td>231</td></tr><tr><td>Cash and cash equivalents</td><td>524</td><td>123</td><td>482</td></tr><tr><td>Other</td><td>223</td><td>211</td><td>254</td></tr></tbody></table>

Table 6: a table with a more serious headings problem

<table><tbody><tr><td>Rainfall (inches)</td><td>Americas</td><td>Asia</td><td>Europe</td><td>Africa</td></tr><tr><td colspan="5">2010</td></tr><tr><td>Average</td><td>104</td><td>201</td><td>193</td><td>144</td></tr><tr><td>24 hour high</td><td>15</td><td>26</td><td>27</td><td>18</td></tr><tr><td>12 hour high</td><td>9</td><td>10</td><td>11</td><td>12</td></tr><tr><td colspan="5">2009</td></tr><tr><td>Average</td><td>133</td><td>244</td><td>155</td><td>166</td></tr><tr><td>24 hour high</td><td>27</td><td>28</td><td>29</td><td>20</td></tr><tr><td>12 hour high</td><td>11</td><td>12</td><td>13</td><td>16</td></tr></tbody></table>

Table 7: year-end statement, non-current assets (£, thousands)

| Non-current assets | 2010 | 2009 | 2008 |
| --- | --- | --- | --- |
| Property | 345 | 445 | 222 |
| Investment | 567 | 654 | 423 |
| Intangibles | 423 | 123 | 453 |

Table 8: year-end statement, current assets (£, thousands)

| Current assets | 2010 | 2009 | 2008 |
| --- | --- | --- | --- |
| Trade and other receivables | 435 | 634 | 231 |
| Cash and cash equivalents | 524 | 123 | 482 |
| Other | 223 | 211 | 254 |

Table 9: rainfall by continent, 2009

| Rainfall (inches) | Americas | Asia | Europe | Africa |
| --- | --- | --- | --- | --- |
| Average | 133 | 244 | 155 | 166 |
| 24 hour high | 27 | 28 | 29 | 20 |
| 12 hour high | 11 | 12 | 13 | 16 |

Table 10: self-contained year-end statement (£, thousands) (multiple layout problems)

<table><tbody><tr><td></td><td colspan="2">2011</td><td colspan="2">2010 restated</td></tr><tr><td>General income</td><td></td><td>250,000</td><td></td><td>200,000</td></tr><tr><td>Increase in value, WIP</td><td></td><td>15,000</td><td></td><td>30,000</td></tr><tr><td></td><td></td><td>265,000</td><td></td><td>230,000</td></tr><tr><td colspan="5">Administrative costs</td></tr><tr><td>Staff costs</td><td>(200,000)</td><td></td><td>(150,000)</td><td></td></tr><tr><td>Early departures</td><td>(10,000)</td><td></td><td>(20,000)</td><td></td></tr><tr><td>Other</td><td>(25,000)</td><td></td><td>(10,000)</td><td></td></tr><tr><td>Depreciation</td><td>(10,000)</td><td></td><td>(10,000)</td><td></td></tr><tr><td colspan="5">Programme costs</td></tr><tr><td>Impairment loss</td><td>(10,000)</td><td></td><td>(5,000)</td><td></td></tr><tr><td>Other</td><td>(5,000)</td><td></td><td>(5,000)</td><td></td></tr><tr><td></td><td>(260,000)</td><td></td><td>(200,000)</td><td></td></tr><tr><td>Surplus</td><td></td><td>5,000</td><td></td><td>30,000</td></tr></tbody></table>

Table 11: self-contained year-end statement (£, thousands) (multiple problems resolved)

<table><tbody><tr><td colspan="2"></td><td>2011</td><td>2010 restated</td></tr><tr><td rowspan="3">Income</td><td>General income</td><td>250,000</td><td>200,000</td></tr><tr><td>Increase in value</td><td>15,000</td><td>30,000</td></tr><tr><td>Total income</td><td>265,000</td><td>230,000</td></tr><tr><td rowspan="4">Administrative costs</td><td>Staff costs</td><td>(200,000)</td><td>(150,000)</td></tr><tr><td>Early departures</td><td>(10,000)</td><td>(20,000)</td></tr><tr><td>Other operating costs</td><td>(25,000)</td><td>(10,000)</td></tr><tr><td>Depreciation</td><td>(10,000)</td><td>(10,000)</td></tr><tr><td rowspan="3">Programme costs</td><td>Impairment loss</td><td>(10,000)</td><td>(5,000)</td></tr><tr><td>Other</td><td>(5,000)</td><td>(5,000)</td></tr><tr><td>Total costs</td><td>(260,000)</td><td>(200,000)</td></tr><tr><td colspan="2">Surplus</td><td>5,000</td><td>30,000</td></tr></tbody></table>

Table 12: merged data cells are not recommended

<table><tbody><tr><td></td><td colspan="2">2008</td><td colspan="2">2009</td></tr><tr><td>Name</td><td>Yes</td><td>No</td><td>Yes</td><td>No</td></tr><tr><td>Bob</td><td>2</td><td>5</td><td>6</td><td>7</td></tr><tr><td>Sue</td><td>3</td><td>8</td><td>4</td><td>7</td></tr><tr><td>Sam</td><td colspan="2">[data relating to both columns in a single cell spanning both]</td><td colspan="2">[data relating to both columns in a single cell spanning both]</td></tr></tbody></table>

Table 13: use of graphic symbols

| Question | Respondent A | Respondent B | Respondent C |
| --- | --- | --- | --- |
| Are you a UK citizen? |  |  |  |
| Are you currently employed? |  |  |  |
| Do you have a driving licence? |  |  |  |

Table 14: symbols replaced by real text

| Question | Respondent A | Respondent B | Respondent C |
| --- | --- | --- | --- |
| Are you a UK citizen? | No | Yes | No |
| Are you currently employed? | Yes | No | Yes |
| Do you have a driving licence? | No | No | Yes |

Table 15: courses offered by Institution X. A = Bachelor of Science, B = Bachelor of Arts, C = Masters, D = Doctorate, E = Diploma

|  | 2006 | 2007 | 2008 | 2009 |
| --- | --- | --- | --- | --- |
| Economics | A, B | A, C | A, B | A, C |
| International relations | A, E | A, E | A, B | A, E |
| Philosophy | A | A | A | A, D |
| Politics | A, D | A, D | A, D | A |
| Mathematics | B, C | B | A, E | A, B |
| English | A, C | A, B | A,B | C |

Table 16: Masters courses offered by Institution X

|  | 2006 | 2007 | 2008 | 2009 |
| --- | --- | --- | --- | --- |
| Economics | No | Yes | Yes | Yes |
| International relations | No | No | No | No |
| Philosophy | No | No | No | No |
| Politics | No | No | No | No |
| Mathematics | Yes | No | No | No |
| English | Yes | Yes | Yes | Yes |

Table 17: accounts, 2011 (£, thousands)

<table><tbody><tr><td colspan="2">Accounting item</td><td>2011</td></tr><tr><td rowspan="3">Income</td><td>General income</td><td>200,000</td></tr><tr><td>Increase in value, WIP</td><td>30,000</td></tr><tr><td>Income subtotal</td><td>230,000</td></tr><tr><td rowspan="4">Administrative costs</td><td>Staff</td><td>150,000</td></tr><tr><td>Early departures</td><td>20,000</td></tr><tr><td>Other operating costs</td><td>10,000</td></tr><tr><td>Depreciation</td><td>10,000</td></tr><tr><td rowspan="2">Programme costs</td><td>Impairment loss</td><td>10,000</td></tr><tr><td>Costs subtotal</td><td>200,000</td></tr><tr><td colspan="2">Balance</td><td>30,000</td></tr></tbody></table>

Table 18: accounts, 2011 (£, thousands)

<table><tbody><tr><td colspan="2">Accounting item</td><td>2011</td></tr><tr><td rowspan="3">Income</td><td>General income</td><td>200,000</td></tr><tr><td>Increase in value, WIP</td><td>30,000</td></tr><tr><td>Income subtotal</td><td>230,000</td></tr><tr><td rowspan="4">Administrative costs</td><td>Staff</td><td>(150,000)</td></tr><tr><td>Early departures</td><td>(20,000)</td></tr><tr><td>Other operating costs</td><td>(10,000)</td></tr><tr><td>Depreciation</td><td>(10,000)</td></tr><tr><td rowspan="2">Programme costs</td><td>Impairment loss</td><td>(10,000)</td></tr><tr><td>Costs subtotal</td><td>(200,000)</td></tr><tr><td colspan="2">Balance</td><td>30,000</td></tr></tbody></table>

Table 19: Human Development Index (HDI) trends, 1980 to 2010. Source: Barro-Lee March, 2010

| Country | 1980 | 1990 | 2000 | 2010 |
| --- | --- | --- | --- | --- |
| Afghanistan | 0.78 | 1.48 | 2.16 | 3.33 |
| Albania | 8.89 | 9.67 | 9.89 | 10.38 |
| Algeria | 4.74 | 3.33 | 5.50 | 7.24 |
| Andorra | 4.98 | 5.63 | 9.09 | 10.35 |
| Angola | - | - | 4.42 | 4.42 |

Table 20: footnotes referenced from within a table

<table><tbody><tr><td colspan="2">Expenditure by function £million</td><td>2009/10</td><td>2010/11<sup>1</sup></td></tr><tr><td rowspan="3">Policy functions</td><td>Financial</td><td>22.5</td><td>30.57</td></tr><tr><td>Information<sup>2</sup></td><td>10.2</td><td>14.8</td></tr><tr><td>Contingency</td><td>2.6</td><td>1.2</td></tr><tr><td rowspan="4">Remunerated functions</td><td>Agency services <sup>3</sup></td><td>44.7</td><td>35.91</td></tr><tr><td>Payments</td><td>22.41</td><td>19.88</td></tr><tr><td>Banking</td><td>22.90</td><td>44.23</td></tr><tr><td>Other</td><td>12.69</td><td>10.32</td></tr></tbody></table>

(1) Provisional total as of publication date.

(2) Costs associated with on-going information programmes.

(3) From the management accounts, net of recoveries and including interest charges

Table 21: footnotes replaced by additional table summary text

<table><tbody><tr><td colspan="2">Expenditure by function £million</td><td>2009/10</td><td>2010/11</td></tr><tr><td rowspan="3">Policy functions</td><td>Financial</td><td>22.5</td><td>30.57</td></tr><tr><td>Information</td><td>10.2</td><td>14.8</td></tr><tr><td>Contingency</td><td>2.6</td><td>1.2</td></tr><tr><td rowspan="4">Remunerated functions</td><td>Agency services</td><td>44.7</td><td>35.91</td></tr><tr><td>Payments</td><td>22.41</td><td>19.88</td></tr><tr><td>Banking</td><td>22.90</td><td>44.23</td></tr><tr><td>Other</td><td>12.69</td><td>10.32</td></tr></tbody></table>

Table 22: referencing multiple endnotes from within a table

| Expenditure £m | **Notes**<br>(Notes located on page [n]) | 2010 | 2011 |
| --- | --- | --- | --- |
| Information | 1 | 10.2 | 14.8 |
| Contingency |  | 2.6 | 1.2 |
| Payments | 3 | 22.41 | 19.88 |
| Banking services | 4 | 22.90 | 44.23 |
| Interest |  | 0.23 | 0.10 |
| Dividends | 23 | 2.5 | 3.68 |
| Other | 9 | 12.69 | 10.32 |

Table 23: simulated table created using tabs and containing no structure

<table><tbody><tr><td></td><td colspan="2">2008</td><td colspan="2">2009</td></tr><tr><td>Name</td><td>Entered</td><td>Completed</td><td>Entered</td><td>Completed</td></tr><tr><td>Bob</td><td>22</td><td>21</td><td>20</td><td>19</td></tr><tr><td>Sue</td><td>44</td><td>12</td><td>12</td><td>10</td></tr></tbody></table>

Table 24: year-end financial statement $( E ,$ thousands)

<table><tbody><tr><td></td><td>2010</td><td>2009</td><td>2008</td></tr><tr><td colspan="4">Non-current assets</td></tr><tr><td>Buildings</td><td>345</td><td>445</td><td>222</td></tr><tr><td>Investment</td><td>567</td><td>654</td><td>423</td></tr><tr><td>Intangibles</td><td>423</td><td>123</td><td>453</td></tr><tr><td colspan="4">Current assets</td></tr><tr><td>Trade</td><td>435</td><td>634</td><td>231</td></tr><tr><td>Cash</td><td>524</td><td>123</td><td>482</td></tr><tr><td>Other</td><td>223</td><td>211</td><td>254</td></tr><tr><td colspan="4">Current liabilities</td></tr><tr><td>Trade liabilities</td><td>154</td><td>125</td><td>421</td></tr><tr><td>Financial debt</td><td>231</td><td>474</td><td>572</td></tr><tr><td>Provisions</td><td>111</td><td>312</td><td>347</td></tr></tbody></table>

Table 25: setting column and row scope via the tags panel

<table><tbody><tr><td></td><td colspan="2">2008</td><td colspan="2">2009</td></tr><tr><td>Name</td><td>Entered</td><td>Won</td><td>Entered</td><td>Won</td></tr><tr><td>Bob</td><td>22</td><td>21</td><td>20</td><td>19</td></tr><tr><td>Sue</td><td>44</td><td>12</td><td>12</td><td>10</td></tr><tr><td>Sam</td><td>16</td><td>4</td><td>45</td><td>30</td></tr></tbody></table>

Table 26: courses offered by Institution X. A = Bachelor of Science, B = Bachelor of Arts, C = Masters, D = Doctorate, E = Diploma

|  | 2006 | 2007 | 2008 | 2009 |
| --- | --- | --- | --- | --- |
| Economics | A, B | A, C | A, C | A, C |
| International relations | A, E | A, E | A, B | A, B |
| Philosophy | A | A | A | A |
| Politics | A, D | A, D | A, B | A |
| Mathematics | B, C | B | A, B | A, B |
| English | A, C | A, B | A,B | A, C |

Table 27: “table” with columns simulated by using tab stops

| Name | Apples | Pears |
| --- | --- | --- |
| Bob Scott | 20 | 25 |
| Susan. P. Arnold-Jones, BA, FRSA, MD | 24 | 15 |
| Sam Holder-Dickinson | 14 | 10 |

Table 28: year-end financial table (£, thousands) – headings problem revisited

<table><tbody><tr><td></td><td>2010</td><td>2009</td><td>2008</td></tr><tr><td colspan="4">Non-current assets</td></tr><tr><td>Buildings</td><td>345</td><td>445</td><td>222</td></tr><tr><td>Investment</td><td>567</td><td>654</td><td>423</td></tr><tr><td>Intangibles</td><td>423</td><td>123</td><td>453</td></tr><tr><td colspan="4">Current assets</td></tr><tr><td>Trade</td><td>435</td><td>634</td><td>231</td></tr><tr><td>Cash</td><td>524</td><td>123</td><td>482</td></tr><tr><td>Other</td><td>223</td><td>211</td><td>254</td></tr><tr><td colspan="4">Current liabilities</td></tr><tr><td>Trade liabilities</td><td>154</td><td>125</td><td>421</td></tr><tr><td>Financial debt</td><td>231</td><td>474</td><td>572</td></tr><tr><td>Provisions</td><td>111</td><td>312</td><td>347</td></tr></tbody></table>

Table 29: multiple headers attributes for each data cell

<table><tbody><tr><td></td><td>South America</td><td>Asia</td><td>Africa</td><td>Australia</td></tr><tr><td colspan="5">2010</td></tr><tr><td>Highest average</td><td>523.6</td><td>467.4</td><td>405.0</td><td>340.5</td></tr><tr><td>Highest in 24 hours</td><td>73.1</td><td>54.1</td><td>27.2</td><td>66.3</td></tr><tr><td>Highest in 12 hours</td><td>42.4</td><td>30.1</td><td>15.9</td><td>40.3</td></tr><tr><td colspan="5">2009</td></tr><tr><td>Highest average</td><td>487.7</td><td>453.6</td><td>398.7</td><td>356</td></tr><tr><td>Highest in 24 hours</td><td>67.2</td><td>53.2</td><td>44.3</td><td>53.8</td></tr><tr><td>Highest in 12 hours</td><td>34.7</td><td>34.1</td><td>29.8</td><td>31.0</td></tr><tr><td colspan="5">2008</td></tr><tr><td>Highest average</td><td>496.7</td><td>444.3</td><td>502.1</td><td>399.6</td></tr><tr><td>Highest in 24 hours</td><td>44.2</td><td>56.7</td><td>32.1</td><td>63.2</td></tr><tr><td>Highest in 12 hours</td><td>30.1</td><td>32.7</td><td>21.9</td><td>40.2</td></tr></tbody></table>