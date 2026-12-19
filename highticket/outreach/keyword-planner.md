# Keyword Planner: 77 keywords to measure

Paste the block below into Google Keyword Planner as-is. It has one keyword per line.

```
1 person infrared sauna
2 person infrared sauna
3 person infrared sauna
3 person sauna
4 person barrel sauna
backyard infrared sauna
backyard sauna
barrel cold plunge
barrel sauna
barrel sauna kit
best cold plunge
cabin sauna
cedar barrel sauna
cedar cold plunge
cold plunge
cold plunge and hot tub
cold plunge barrel
cold plunge chiller
cold plunge chiller 1 hp
cold plunge for business
cold plunge for gym
cold plunge for home
cold plunge kit
cold plunge tub
cold plunge with chiller
cold tub
commercial cold plunge
commercial ice bath
contrast therapy
contrast therapy tub
electric sauna heater
family infrared sauna
full spectrum infrared sauna
harvia sauna heater
home infrared sauna
home sauna kit
hot and cold plunge
hot cold plunge tub
ice barrel
ice barrel 500
ice bath
ice bath chiller
ice bath for home
ice bath tub
ice plunge
indoor sauna
indoor sauna kit
infrared sauna
infrared sauna for 3
infrared sauna outdoor
insulated cold plunge
low emf infrared sauna
morozko forge
one person sauna
outdoor barrel sauna
outdoor cold plunge
outdoor infrared sauna
outdoor infrared sauna 2 person
outdoor sauna
outdoor sauna cabin
outdoor sauna kit
penguin chiller
sauna heater
sauna heater 240v
sauna room kit
sauna stove electric
single person infrared sauna
small infrared sauna
traditional sauna
upright cold plunge
water chiller for cold plunge
wood burning sauna heater
wood burning sauna stove
wood cold plunge
wood fired sauna heater
wood sauna heater
wooden cold plunge tub
```

## Steps to export

1. Go to ads.google.com. Open **Tools**, then **Planning**, then **Keyword Planner**.
2. Choose **Get search volume and forecasts**. Paste the list and click **Get started**.
3. At the top, set the location to **United States** and the language to **English**. Set the date range to the **last 12 months**.
4. Open the **Historical metrics** tab. Click the download icon and pick **Plan historical metrics** as a **.csv** file.
5. Send the CSV back. It gets loaded with:
   `python -m product_finder import-demand <file.csv>`, then `python -m product_finder score` and `python -m product_finder report`.

Without active ad spend, Google shows ranges such as 10K–100K, not exact numbers. The finder handles a range this way:
- If the whole range is under 30,000/month, the product fails.
- If the range straddles 30,000, the product stays at "check" until there is an exact number.

Running a small campaign for a few days unlocks exact numbers.
