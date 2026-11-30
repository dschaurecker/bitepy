# Simulation

The `Simulation` class enables users to initialize simulation instances, set parameters, load the preprocessed LOB Data into the simulation, run the simulation, and return results.
Conceptually, you first set the parameters of the simulation (battery, dynamic programming, and simulation settings), then decide which days of LOB data to feed, before subsequently running the simulation for the desired amount of time. Order book traversals and optimizations happen in C++, while pre-/post-processing and settings are done in Python. Results are returned as Pandas dataframes and can be fed into the post-processing described below.

## Quarter-hour simulations

Set `product_type="15min"` on both `bitepy.Data` and `bitepy.Simulation`.
A simulation uses one delivery duration. The default is `"1h"`. Market
order quantities and power limits are in MW. Positions, storage and traded
energy in the simulation logs are in MWh. For example, 4 MW over a
quarter hour is 1 MWh. Rewards are in euros and prices are in €/MWh.
Quarter-hour result tables include `product_duration_minutes` and column units
in their pandas attributes.

## Migrating quote consumers

`Simulation.return_vol_price_pairs()` now returns `avg_price` in €/MWh.
Replace reads of the old `price_full` column with `avg_price` when using a
unit price. The engine reports the average at cent precision, and this
method does not return a total cash amount. Both quoted prices are missing
when the order book cannot fill the entire request.

Pass the requested quantities in whole MW. The returned `volume` is
signed MWh for the delivery period, with positive values for buys and
negative values for sells.

::: bitepy.Simulation
