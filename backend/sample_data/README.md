# Sample data

Everything here is made up, for trying out and testing the application. Never add real customers, POs or prices.

| File | Use |
| --- | --- |
| `business-central.json` | Customers and items for the simulated Business Central: `python -m app.cli load-demo-data` |
| `purchase-orders/` | POs to upload with the customer email `orders@northwind.example`. The second one needs a person, because its color is unknown |

## Kept apart from production

- The application's container image leaves this folder out.
- Sample records go into their own database schema, `bc_simulator`.
- With `IOP_ENVIRONMENT=production`, the simulator can't be selected, sample data can't be loaded, and the application
  refuses to start on a database that holds sample customers or orders.
- Production gets its own new database, document storage and keys. Never copy a test database into it.
