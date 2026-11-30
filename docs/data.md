# Data Preprocessing

Our `Data` class allows users to read-in raw zipped LOB Data from EPEX (2020 and later), process them accordingly and save each trading day as a separate CSV file. All Data is ultimately stored in UTC timezone format.
Inputs to the parsing function simply are the `start-day` and `end-day` of the data we want to parse, plus the `path` to the zipped EPEX market data.

Use `Data(product_type="15min")` with `market_type="EPEX"` to select
quarter-hour products. Raw Nord Pool parsing uses the hourly mode. Hourly
products remain the default for `Data()`.

Convert the parsed CSVs with the same product type. Quarter-hour CSVs and
order DataFrames require `product_duration_minutes=15` on every row. Their
delivery starts must align to the UTC quarter-hour grid. The parser writes
the duration column for you. Quarter-hour binaries include the duration in
their header. Existing hourly CSVs and binaries are supported.

For 2021 and later EPEX archives, install `bitepy[fast]` and use
`Data(product_type="15min").parse_market_data_fast(..., market_type="EPEX")`
for quarter-hour parsing. For hourly parsing, use `Data()`. Call the fast
method inside an `if __name__ == "__main__"` guard when running it from a
script. Convert the resulting CSVs with the same `Data` product type.

::: bitepy.Data
