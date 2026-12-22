# T09: the model got stuck in a field it could not finish

Customer: logistics. Schema `customers/c07-shipment-event.json`, vocabulary `o200k`.

The engine allowed `"tracking":"1Z0` and then letters it could never complete into a valid tracking number:
the model kept writing until the response was cut off at its length limit. Every mask should leave a way
to finish the document.
