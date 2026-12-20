// Road tolls: a vehicle class picks a rate, and the prover shows the total paid
// covers every gantry it passed.
global RATES: [u32; 3] = [4, 9, 15];

fn rate_for(class: u8) -> u32 {
    RATES[class as u32]
}

fn total(classes: [u8; 4], passes: [u32; 4]) -> u32 {
    let mut sum = 0;
    for i in 0..4 {
        sum += rate_for(classes[i]) * passes[i];
    }
    sum
}

fn main(classes: [u8; 4], passes: [u32; 4], paid: pub u32, receipts: [u32]) -> pub bool {
    let owed = total(classes, passes);
    paid >= owed
}

fn audit(owed: pub u32, paid: u32) -> pub bool {
    owed <= paid
}
