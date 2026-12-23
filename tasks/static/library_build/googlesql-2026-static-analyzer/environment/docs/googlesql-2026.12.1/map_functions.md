# Map functions

GoogleSQL supports the following map functions.

### Function list

<table>
  <thead>
    <tr>
      <th>Name</th>
      <th>Summary</th>
    </tr>
  </thead>
  <tbody>

<tr>
  <td><a href="#map_cardinality"><code>MAP_CARDINALITY</code></a>
</td>
  <td>Gets the number of keys in a map.</td>
</tr>

<tr>
  <td><a href="#map_contains_key"><code>MAP_CONTAINS_KEY</code></a>
</td>
  <td>Checks if a key is in a map.</td>
</tr>

<tr>
  <td><a href="#map_delete"><code>MAP_DELETE</code></a>
</td>
  <td>Deletes one or more key-value pairs in a map.</td>
</tr>

<tr>
  <td><a href="#map_empty"><code>MAP_EMPTY</code></a>
</td>
  <td>Checks if a map is empty.</td>
</tr>

<tr>
  <td><a href="#map_entries_sorted"><code>MAP_ENTRIES_SORTED</code></a>
</td>
  <td>Gets an array of key-value pairs from a map, sorted in ascending order by key.</td>
</tr>

<tr>
  <td><a href="#map_entries_unsorted"><code>MAP_ENTRIES_UNSORTED</code></a>
</td>
  <td>Gets an array of key-value pairs from a map, in no particular order.</td>
</tr>

<tr>
  <td><a href="#map_filter"><code>MAP_FILTER</code></a>
</td>
  <td>Filters out unwanted key-value pairs in a map.</td>
</tr>

<tr>
  <td><a href="#map_from_array"><code>MAP_FROM_ARRAY</code></a>
</td>
  <td>Converts an array into a map.</td>
</tr>

<tr>
  <td><a href="#map_get"><code>MAP_GET</code></a>
</td>
  <td>Gets the value for a key in a map.</td>
</tr>

<tr>
  <td><a href="#map_insert"><code>MAP_INSERT</code></a>
</td>
  <td>Inserts one or more key-value pairs in a map.</td>
</tr>

<tr>
  <td><a href="#map_insert_or_replace"><code>MAP_INSERT_OR_REPLACE</code></a>
</td>
  <td>Inserts or replaces one or more key-value pairs in a map.</td>
</tr>

<tr>
  <td><a href="#map_keys_sorted"><code>MAP_KEYS_SORTED</code></a>
</td>
  <td>Gets an array of keys from a map, sorted in ascending order.</td>
</tr>

<tr>
  <td><a href="#map_keys_unsorted"><code>MAP_KEYS_UNSORTED</code></a>
</td>
  <td>Gets an array of keys from a map, in no particular order.</td>
</tr>

<tr>
  <td><a href="#map_replace"><code>MAP_REPLACE</code></a>
</td>
  <td>Replaces one or more values in a map.</td>
</tr>

<tr>
  <td><a href="#map_values_sorted"><code>MAP_VALUES_SORTED</code></a>
</td>
  <td>Gets an array of values from a map, sorted in ascending order.</td>
</tr>

<tr>
  <td><a href="#map_values_sorted_by_key"><code>MAP_VALUES_SORTED_BY_KEY</code></a>
</td>
  <td>Gets an array of values from a map, sorted in ascending order by key.</td>
</tr>

<tr>
  <td><a href="#map_values_unsorted"><code>MAP_VALUES_UNSORTED</code></a>
</td>
  <td>Gets an array of values from a map, in no particular order.</td>
</tr>

  </tbody>
</table>

### `MAP_CARDINALITY`

```googlesql
MAP_CARDINALITY(input_map)
```

**Description**

Gets the number of keys in a map.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map.
    If this value is `NULL`, the function returns `NULL`.

**Return type**

`INT64`

**Examples**

In the following query, the number of keys in a map called `input_map` is
returned:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('color', 'red'), ('condition', 'good'), ('year', '2023')]) AS input_map)
SELECT
  MAP_CARDINALITY(input_map) AS results
FROM t

/*---------+
 | results |
 +---------+
 | 3       |
 +---------*/
```

### `MAP_CONTAINS_KEY`

```googlesql
MAP_CONTAINS_KEY(input_map, key_to_find)
```

**Description**

Checks if a key is in a map. Returns `TRUE` if the key is found. Otherwise,
returns `FALSE`.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to search.
    If this value is `NULL`, the function returns `NULL`.
+   `key_to_find`: The key to find in the map.

**Return type**

`BOOL`

**Examples**

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('color', 'red')]) AS input_map)
SELECT
  MAP_CONTAINS_KEY(input_map, 'color') AS color_key,
  MAP_CONTAINS_KEY(input_map, 'shape') AS shape_key
FROM t

/*-----------+-----------+
 | color_key | shape_key |
 +-----------+-----------+
 | true      | false     |
 +-----------+-----------*/
```

### `MAP_DELETE`

```googlesql
MAP_DELETE(input_map, key[, ...])
```

**Description**

Deletes one or more key-value pairs in a map.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that contains one or more key-value pairs to
    delete. If this value is `NULL`, the function returns `NULL`.
+   `key`: A key to remove from the map. If the key isn't in `input_map`, it's
    ignored.

**Return type**

`MAP<K,V>`

**Examples**

In the following query, the keys `c` and `b` are removed from a map called
`input_map`. The key `d` is ignored because it's not in `input_map`:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('a', 1), ('b', 2), ('c', 3)]) AS input_map)
SELECT
  MAP_DELETE(
    input_map,
    'a', 'c', 'd'
  ) AS results
FROM t

/*----------+
 | results  |
 +----------+
 | {"b": 2} |
 +----------*/
```

### `MAP_EMPTY`

```googlesql
MAP_EMPTY(input_map)
```

**Description**

Checks if a map is empty. Returns `TRUE` if the map is empty, otherwise `FALSE`.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to search.
    If this value is `NULL`, the function returns `NULL`.

**Return type**

`BOOL`

**Example**

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY(CAST([] AS ARRAY<STRUCT<INT64, INT64>>)) AS input_map)
SELECT
  MAP_EMPTY(input_map) AS empty
FROM t

/*-------+
 | empty |
 +-------+
 | true  |
 +-------*/
```

### `MAP_ENTRIES_SORTED`

```googlesql
MAP_ENTRIES_SORTED(input_map)
```

**Description**

Gets an array of key-value pairs from a map, sorted in ascending order by key.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to query.
    If this value is `NULL`, the function returns `NULL`.

**Return type**

`ARRAY<STRUCT<K,V>>`

**Examples**

The following query gets key-value pairs, sorted in ascending order by key, from
a map created from an array:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('b', 1), ('a', 2), ('c', 3)]) AS input_map)
SELECT MAP_ENTRIES_SORTED(input_map) AS results
FROM t

/*--------------------------------------------------------+
 | results                                                |
 +--------------------------------------------------------+
 | [{a key, 2 value}, {b key, 1 value}, {c key, 3 value}] |
 +--------------------------------------------------------*/
```

### `MAP_ENTRIES_UNSORTED`

```googlesql
MAP_ENTRIES_UNSORTED(input_map)
```

**Description**

Gets an array of key-value pairs from a map, in no particular order.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to query.
    If this value is `NULL`, the function returns `NULL`.

**Return type**

`ARRAY<STRUCT<K,V>>`

**Examples**

The following query gets key-value pairs, in no particular order, from a map
created from an array:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('b', 1), ('a', 2), ('c', 3)]) AS input_map)
SELECT MAP_ENTRIES_UNSORTED(input_map) AS results
FROM t

/*--------------------------------------------------------+
 | results                                                |
 +--------------------------------------------------------+
 | [{a key, 2 value}, {b key, 1 value}, {c key, 3 value}] |
 +--------------------------------------------------------*/
```

### `MAP_FILTER`

```googlesql
MAP_FILTER(input_map, (k, v) -> condition)
```

**Description**

Filters out unwanted key-value pairs in a map.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to filter.
    If this value is `NULL`, the function returns `NULL`.
+   `(k, v) -> condition`: A lambda expression that determines whether a
    key-value pair should be removed from the resulting map. If the expression
    evaluates to `FALSE` or `NULL`, the key-value pair is removed from the
    resulting map.

    + `k`: An alias that represents a key in a map.

    + `v`: An alias that represents a value in a map.

    + `condition`: A `BOOL` expression that represents the predicate that
      filters the map.

**Return type**

`MAP<K,V>`

**Examples**

In the following query, some key-value pairs are filtered out of the resulting
map. In `results_a`, the `NULL` key is removed. In `results_b`, all keys with
values greater than `4` are removed. In `results_c`, all keys are removed.

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('a', 1), (NULL, 3), ('c', 5)]) AS input_map)
SELECT
  MAP_FILTER(input_map, (k, v) -> k IS NOT NULL) AS results_a,
  MAP_FILTER(input_map, (k, v) -> v < 4) AS results_b,
  MAP_FILTER(input_map, (k, v) -> FALSE) AS results_c
FROM t

/*--------------------------------------------------+
 | results_a        | results_b         | results_c |
 +--------------------------------------------------+
 | {"a": 1, "c": 5} | {NULL: 3, "a": 1} | {}        |
 +--------------------------------------------------*/
```

### `MAP_FROM_ARRAY`

```googlesql
MAP_FROM_ARRAY(input_array)
```

**Description**

Constructs a map from an array of struct pairs.

**Definitions**

+   `input_array`: An `ARRAY<STRUCT<K,V>>` value that represents an array
    of key-value pairs.

**Details**

+   If `input_array` is `NULL`, the function returns `NULL`.
+   In `STRUCT<K,V>`, the field names are ignored.
+   Duplicate keys aren't allowed in `input_array`; an error is produced if
    duplicates are present.

**Return type**

`MAP<K,V>`

**Examples**

In the following query, an array of key-value pairs is converted to a map and
then the value for key `c` is returned.

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('a', 1), ('b', 2), ('c', 3)]) AS input_map)
SELECT
  input_map['c'] AS value
FROM t

/*-------+
 | value |
 +-------+
 | 3     |
 +-------*/
```

### `MAP_GET`

```googlesql
MAP_GET(input_map, key_to_find[, backup_value])
```

**Description**

Gets the value for a key in a map. If no key is found, returns the specified
backup value.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to search. If
    `input_map` is `NULL`, the function returns `NULL`.
+   `key_to_find`: The key of type `K` to find in the map.
+   `backup_value`: The value of type `V` to return if `key_to_find` isn't in
    the map. The default value is `NULL`.

Note: Don't attempt to test for a key's presence in the map by using
`MAP_GET(input_map, key) IS NULL`. It is possible for keys to be present
that have `NULL` as their value. To avoid false negatives, test for key
presence using the `MAP_CONTAINS_KEY` function instead.

**Return type**

`V`

**Examples**

In the following query, the value for a key is returned if the value is found,
otherwise it returns a backup value:

* In `results_a`, key `a` is found and its value `2` is returned.
* In `results_b`, key `x` isn't found, so the `NULL` is returned.
* In `result_c`, key `x` isn't found, so the backup value `-1` is returned.
* In `result_d`, the key `NULL` is found, so the value `3` is returned and the
  backup value is ignored.

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('a', 2), (NULL, 3)]) AS input_map)
SELECT
  MAP_GET(input_map, 'a') AS results_a,
  MAP_GET(input_map, 'x') AS results_b,
  MAP_GET(input_map, 'x', -1) AS results_c,
  MAP_GET(input_map, NULL, -2) AS results_d,
FROM t

/*-----------+-----------+-----------+-----------+
 | results_a | results_b | results_c | results_d |
 +-----------+-----------+-----------+-----------+
 | 2         | NULL      | -1        | 3         |
 +-----------+-----------+-----------+-----------*/
```

### `MAP_INSERT`

```googlesql
MAP_INSERT(input_map, key_value_pair[, ...])
```

**Description**

Inserts one or more key-value pairs in a map.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to update.
    If this value is `NULL`, the function returns `NULL`.
+   `key_value_pair`: The key-value pair to insert in the map, using this
    format: `key, value`. Attempting to insert a key that is already in the map
    results in an error.

**Return type**

`MAP<K,V>`

**Examples**

In the following query, two new key-value pairs are added:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('a', 1), ('b', 2)]) AS input_map)
SELECT
  MAP_INSERT(input_map, 'x', 4, 'y', 5) AS results_a,
FROM t

/*----------------------------------+
 | results_a                        |
 +----------------------------------+
 | {"a": 1, "b": 2, "x": 4, "y": 5} |
 +----------------------------------*/
 ```

In the following query, the key `b` already exists in the map, so attempting
to insert it results in an error:

```googlesql
-- Error: Key 'b' already exists in map
WITH t AS
  (SELECT MAP_FROM_ARRAY([('a', 1), ('b', 2)]) AS input_map)
SELECT
  MAP_INSERT(input_map, 'b', 99, 'x', 4) AS results_b,
FROM t
```

### `MAP_INSERT_OR_REPLACE`

```googlesql
MAP_INSERT_OR_REPLACE(input_map, key_value_pair[, ...])
```

**Description**

Inserts or replaces one or more key-value pairs in a map.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to update.
    If this value is `NULL`, the function returns `NULL`.
+   `key_value_pair`: The key-value pair to insert or replace in the map,
    using this format: `key, value`. If the key is found in the map, the key's
    value is updated.

**Return type**

`MAP<K,V>`

**Examples**

In the following query, key-value pairs are inserted in a map.
In `results_a`, two new key-value pairs are added.
In `results_b`, the existing key `b` is updated with a new value, and an
additional key-value pair is added.

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('a', 1), ('b', 2)]) AS input_map)
SELECT
  MAP_INSERT_OR_REPLACE(input_map, 'x', 4, 'y', 5) AS results_a,
  MAP_INSERT_OR_REPLACE(input_map, 'b', 99, 'x', 4) AS results_b,
FROM t

/*--------------------------------------------------------------+
 | results_a                        | results_b                 |
 +--------------------------------------------------------------+
 | {"a": 1, "b": 2, "x": 4, "y": 5} | {"a": 1, "b": 99, "x": 4} |
 +--------------------------------------------------------------*/

```

### `MAP_KEYS_SORTED`

```googlesql
MAP_KEYS_SORTED(input_map)
```

**Description**

Gets an array of keys from a map, sorted in ascending order.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to query.
    If this value is `NULL`, the function returns `NULL`.

**Return type**

`ARRAY<K>`

**Examples**

The following query gets a list of keys, sorted in ascending order, from
a map created from an array:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('b', 1), ('a', 2), ('c', 3)]) AS input_map)
SELECT MAP_KEYS_SORTED(input_map) AS results
FROM t

/*-----------+
 | results   |
 +-----------+
 | [a, b, c] |
 +-----------*/
```

### `MAP_KEYS_UNSORTED`

```googlesql
MAP_KEYS_UNSORTED(input_map)
```

**Description**

Gets an array of keys from a map, in no particular order.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to query.
    If this value is `NULL`, the function returns `NULL`.

**Return type**

`ARRAY<K>`

**Examples**

The following query gets a list of keys, in no particular order, from
a map created from an array:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('b', 1), ('a', 2), ('c', 3)]) AS input_map)
SELECT MAP_KEYS_UNSORTED(input_map) AS results
FROM t

/*-----------+
 | results   |
 +-----------+
 | [a, b, c] |
 +-----------*/
```

### `MAP_REPLACE`

```googlesql
MAP_REPLACE(input_map, { key_value_pair[, ...] | key[, ...], (v) -> value_expression } )

key_value_pair:
  {
    key, value
  }

```

**Description**

Replaces one or more values in a map.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to update.
    If this value is `NULL`, the function returns `NULL`.
+   `key_value_pair`: The key-value pair to update in the map.
    For each pair, you can use a key with a value or a lambda value:

    +   `key`: A key in the map. If `key` doesn't match any existing key,
        an error is produced.

    +   `value`: The new value for the key.
+   `v`: A lambda alias that represents an existing value in a map. When the
    lambda expression is present, it is applied only to the keys provided.
+   `value_expression`: The predicate that updates the value for `v`.

**Return type**

`MAP<K,V>`

**Examples**

In the following query, the values for keys `a`, `b`, and `c` are updated for
a map called `input_map`:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('a', 1), ('b', 2), ('c', 3)]) AS input_map)
SELECT
  MAP_REPLACE(
    input_map,
    'b', 40,
    'a', 50,
    'c', 60
  ) AS results,
FROM t

/*-----------------------------------+
 | results                           |
 +-----------------------------------+
 | {"a": 50, "b": 40, "c": 60}       |
 +-----------------------------------*/
```

Here, a lambda expression is used to increment the values keyed by `a` and `c`
by 100:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('a', 1), ('b', 2), ('c', 3)]) AS input_map)
SELECT
  MAP_REPLACE(
    input_map,
    'a',
    'c',
    (v) -> v + 100
  ) AS results
FROM t

/*------------------------------------+
 | results                            |
 +------------------------------------+
 | {"a": 101, "b": 2, "c": 103}       |
 +------------------------------------*/
```

In the following query, an error is produced because key `x` doesn't exist
in the map called `input_map`:

```googlesql
-- Error: x doesn't exist in input_map.
WITH t AS
  (SELECT MAP_FROM_ARRAY([('a', 1), ('b', 2), ('c', 3)]) AS input_map)
SELECT
  MAP_REPLACE(
    input_map,
    'x', 60
  ) AS results,
FROM t
```

### `MAP_VALUES_SORTED`

```googlesql
MAP_VALUES_SORTED(input_map)
```

**Description**

Gets an array of values from a map, sorted in ascending order.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to query. The value
    type `V` must be orderable. If this value is `NULL`, the function returns
    `NULL`.

**Return type**

`ARRAY<V>`

**Examples**

The following query gets the values, sorted in ascending order (`1`, `2`, `3`),
from a map created from an array:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('b', 2), ('a', 3), ('c', 1)]) AS input_map)
SELECT MAP_VALUES_SORTED(input_map) AS results
FROM t

/*-----------+
 | results   |
 +-----------+
 | [1, 2, 3] |
 +-----------*/
```

### `MAP_VALUES_SORTED_BY_KEY`

```googlesql
MAP_VALUES_SORTED_BY_KEY(input_map)
```

**Description**

Gets an array of values from a map, sorted in ascending order by key.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to query. The key
    type `K` must be orderable. If this value is `NULL`, the function returns
    `NULL`.

**Return type**

`ARRAY<V>`

**Examples**

The following query gets the values from a map created from an array,
sorted in ascending order by key (`'a'`, `'b'`, `'c'`):

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('b', 1), ('a', 2), ('c', 3)]) AS input_map)
SELECT MAP_VALUES_SORTED_BY_KEY(input_map) AS results
FROM t

/*-----------+
 | results   |
 +-----------+
 | [2, 1, 3] |
 +-----------*/
```

### `MAP_VALUES_UNSORTED`

```googlesql
MAP_VALUES_UNSORTED(input_map)
```

**Description**

Gets an array of values from a map, in no particular order.

**Definitions**

+   `input_map`: A `MAP<K,V>` value that represents the map to query.
    If this value is `NULL`, the function returns `NULL`.

**Return type**

`ARRAY<V>`

**Examples**

The following query gets the values, in no particular order, from
a map created from an array:

```googlesql
WITH t AS
  (SELECT MAP_FROM_ARRAY([('b', 1), ('a', 2), ('c', 3)]) AS input_map)
SELECT MAP_VALUES_UNSORTED(input_map) AS results
FROM t

/*-----------+
 | results   |
 +-----------+
 | [2, 1, 3] |
 +-----------*/
```
