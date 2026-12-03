Level : [Normal, Warning, Critical]

classify : Dec -> Level
classify = |reading|
    if reading > 90 Critical else if reading > 75 Warning else Normal

alert : Level -> Str
alert = |level|
    match level {
        Critical => "page the on-call engineer"
        Warning => "open a ticket"
        Normal => "no action"
        Unknown => "check the sensor"
    }

log_alerts! : List(Dec) => {}
log_alerts! = |readings| {
    for r in readings {
        echo!(alert(classify(r)))
    }
}

main! = |_args| {
    log_alerts!([72.5, 88.0, 93.1])
    Ok({})
}
