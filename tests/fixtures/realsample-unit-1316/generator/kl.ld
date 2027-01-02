/* kl.ld — page-isolated stage-code sections for the packed sample.
 * Each klstageN output section is page-aligned and padded to a page
 * boundary, so the shell can mprotect exactly [start, stop) and rewrite
 * the section in place (decrypt / re-encrypt rolling windows). */
SECTIONS {
  klstage1 : ALIGN(4096) {
    __klstage1_start = .;
    KEEP(*(klstage1))
    . = ALIGN(4096);
    __klstage1_stop = .;
  }
  klstage2 : ALIGN(4096) {
    __klstage2_start = .;
    KEEP(*(klstage2))
    . = ALIGN(4096);
    __klstage2_stop = .;
  }
  klstage3 : ALIGN(4096) {
    __klstage3_start = .;
    KEEP(*(klstage3))
    . = ALIGN(4096);
    __klstage3_stop = .;
  }
  __klregion_end = .;
}
INSERT AFTER .text;
