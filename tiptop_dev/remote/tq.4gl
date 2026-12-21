# tq.4gl - read-only query helper deployed by tiptop_dev (Claude Code).
# Usage: fglrun tq.42m "<SELECT ...>"
# Runs the query through DBMS_XMLGEN (which only executes queries) on the TIPTOP 'ds'
# connection from fglprofile, and prints one <ROW>...</ROW> XML fragment per line.
MAIN
  DEFINE l_sql VARCHAR(4000), l_row VARCHAR(4000)
  DATABASE ds
  WHENEVER ERROR CONTINUE
  LET l_sql = ARG_VAL(1)
  PREPARE p1 FROM "SELECT extract(value(t),'/ROW').getstringval() FROM TABLE(XMLSEQUENCE(XMLTYPE(NVL(dbms_xmlgen.getxml(?),'<ROWSET/>')).extract('/ROWSET/ROW'))) t"
  IF SQLCA.SQLCODE THEN
     DISPLAY "__TQ_ERROR__ ", SQLCA.SQLCODE, " ", SQLERRMESSAGE
     EXIT PROGRAM 1
  END IF
  DECLARE c1 CURSOR FOR p1
  OPEN c1 USING l_sql
  IF SQLCA.SQLCODE THEN
     DISPLAY "__TQ_ERROR__ ", SQLCA.SQLCODE, " ", SQLERRMESSAGE
     EXIT PROGRAM 1
  END IF
  WHILE TRUE
     FETCH c1 INTO l_row
     IF SQLCA.SQLCODE = 100 THEN EXIT WHILE END IF
     IF SQLCA.SQLCODE THEN
        DISPLAY "__TQ_ERROR__ ", SQLCA.SQLCODE, " ", SQLERRMESSAGE
        EXIT PROGRAM 1
     END IF
     DISPLAY "__TQ_ROW__", l_row CLIPPED
  END WHILE
  DISPLAY "__TQ_END__"
END MAIN
