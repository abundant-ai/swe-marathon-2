SELECT dish_id, COUNT(*), COUNT(order_id), SUM(qty) FROM order_items GROUP BY dish_id
