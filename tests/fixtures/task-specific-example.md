# Builder

## Owns
Writing the handler for the route /v1/orders/{id} and the field `order_total` in the orders table.

## Picks up work
A stage message from the planner.

## Passes work on
To the checker, once the route answers HTTP 500 for a missing order.

## Says no when
- The change is the best, fastest and most complete way to keep going.
