import invoice from "./invoice";
import creditNote from "./creditNote";

// The key here is the `kind` prop on <Desk kind="..." />.
// To add a new list, import its config and add one line.
export const WORKLISTS = {
    invoice,
    credit_note: creditNote,
};