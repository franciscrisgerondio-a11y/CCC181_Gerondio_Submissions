# Concurrency: calling the next group safely

## The race

Before Week 6, Call next first read the oldest waiting ticket and then updated it. If two organizers pressed the button at the same moment, both requests could read the same ticket before either one wrote. Both would call the same group, and the next group would be skipped.

## Two terminal test

Court id used: 16 (Court 1), with 2 waiting tickets: id 10 (number 4) and id 12 (number 5)

### With FOR UPDATE

Both terminals ran:

```sql
BEGIN;
SELECT id, number FROM tickets WHERE court_id = 16 AND status = 'waiting'
ORDER BY number LIMIT 1 FOR UPDATE;
```

Terminal 1 ran `BEGIN;` and the query. It returned ticket 10 and held the lock:

```
pivotpb=*# SELECT id, number FROM tickets WHERE court_id = 16 AND status = 'waiting' ORDER BY number LIMIT 1 FOR UPDATE;
 id | number
----+--------
 10 |      4
(1 row)
```

Terminal 2 ran `BEGIN;` and the same query. It waited and did not return until terminal 1 ran `COMMIT;`. Then it returned the same ticket:

```
pivotpb=*# SELECT id, number FROM tickets WHERE court_id = 16 AND status = 'waiting' ORDER BY number LIMIT 1 FOR UPDATE;
 id | number
----+--------
 10 |      4
(1 row)
```

Both organizers ended up with ticket 10. If both had then updated it to called, the same group would be called twice and ticket 12 would be skipped. The lock only made the second one wait, it did not stop the duplicate.

### With FOR UPDATE SKIP LOCKED

Both terminals ran `BEGIN;` and the same query with `FOR UPDATE SKIP LOCKED` at the end.

Terminal 1 got ticket 10 and held the lock:

```
pivotpb=*# SELECT id, number FROM tickets WHERE court_id = 16 AND status = 'waiting' ORDER BY number LIMIT 1 FOR UPDATE SKIP LOCKED;
 id | number
----+--------
 10 |      4
(1 row)
```

Terminal 2 did not wait. It skipped the locked row and returned the next ticket:

```
pivotpb=*# SELECT id, number FROM tickets WHERE court_id = 16 AND status = 'waiting' ORDER BY number LIMIT 1 FOR UPDATE SKIP LOCKED;
 id | number
----+--------
 12 |      5
(1 row)
```

Two organizers now get two different groups, which is exactly what Call next needs.

## How the app uses it

`call_next(court_id)` in `queries.py` selects the oldest waiting ticket with `with_for_update(skip_locked=True)`, sets it to called, and commits. The commit releases the lock. If anything fails before the commit, the transaction is rolled back and nothing changes. The dashboard button and, later, the API endpoint use the same function.

## The same kind of race in my own setting

Two groups join the same court at the same moment. Each request works out the next ticket number as the last number plus one, so both could pick the same number. A row lock cannot help here, because the new row does not exist yet. The database protects it with `UNIQUE (court_id, number)`. The second insert fails with an IntegrityError, and the join route catches it and tries again with the new last number, up to 3 times.

A second race is one browser tapping Join twice. The partial unique index `uq_tickets_one_active_per_court` allows only one waiting or called ticket per visitor per court, so the second insert is rejected and the visitor is sent to the ticket they already have.

| Race | Protected by |
| --- | --- |
| Two organizers call the same group | Row lock (`FOR UPDATE SKIP LOCKED`) |
| Two groups get the same ticket number | UNIQUE constraint, plus a retry |
| One visitor joins the same court twice | Partial UNIQUE index |
