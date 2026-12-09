"""Catalogue of diagnosable situations (findings) for beginner SQL.

Each finding carries the domain knowledge a help turn may use, graded by how
much it reveals. The help ladder is the same for every theory; theories choose
*which move* to make and *how far up the ladder* to go:

  symptom  (level 1) what is visibly wrong in the result, no cause
  locate   (level 2) which clause or concept is involved, no fix
  rule     (level 3) the SQL rule that applies, stated generally
  example  (level 3) an isomorphic worked example on other tables
  reveal   keywords whose mention below level 2 would give the fix away
           (UPPERCASE entries match as case-sensitive SQL words, others as
           case-insensitive substrings)
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class FindingSpec:
    code: str
    kc: str | None
    clause: str              # select | from | join | where | group | having | order | distinct | none
    symptom: dict
    locate: dict
    rule: dict
    example: dict = field(default_factory=dict)
    reveal: tuple = ()


def _t(fr, en):
    return {"fr": fr, "en": en}


SPECS: dict[str, FindingSpec] = {}


def _add(*args, **kw):
    s = FindingSpec(*args, **kw)
    SPECS[s.code] = s


# ------------------------------------------------------------ execution errors
_add("syntax", None, "none",
     _t("Le serveur ne comprend pas la forme de la requête.", "The server cannot parse the query."),
     _t("Relis la requête clause par clause : un mot-clé, une virgule ou une parenthèse est mal placé.",
        "Read the query clause by clause: a keyword, comma or parenthesis is misplaced."),
     _t("Une requête suit l'ordre SELECT … FROM … WHERE … GROUP BY … HAVING … ORDER BY ; les éléments d'une liste sont séparés par des virgules ; les chaînes sont entre apostrophes simples.",
        "A query follows the order SELECT … FROM … WHERE … GROUP BY … HAVING … ORDER BY; list items are separated by commas; strings use single quotes."))
_add("unknown_table", "select", "from",
     _t("Le serveur ne trouve pas une des tables nommées.", "The server cannot find one of the tables you named."),
     _t("Le problème est dans la clause FROM : compare le nom de table au schéma.",
        "The problem is in the FROM clause: compare the table name with the schema."),
     _t("Une table doit être nommée exactement comme dans le schéma (ORA-00942).",
        "A table must be named exactly as in the schema (ORA-00942)."))
_add("unknown_column", "select", "select",
     _t("Le serveur ne reconnaît pas un des noms employés (ORA-00904).",
        "The server does not recognise one of the names you used (ORA-00904)."),
     _t("Vérifie chaque nom de colonne contre le schéma. Attention : entre guillemets doubles, \"x\" est un nom de colonne ; une valeur texte s'écrit entre apostrophes 'x'.",
        "Check every column name against the schema. Careful: in double quotes, \"x\" is a column name; a text value uses single quotes 'x'."),
     _t("Oracle cherche une colonne pour tout identifiant : 'Montreal' est une valeur, \"Montreal\" ou Montreal sont des noms de colonnes.",
        "Oracle looks up a column for every identifier: 'Montreal' is a value, \"Montreal\" or Montreal are column names."))
_add("ambiguous_column", "inner_join", "select",
     _t("Une colonne existe dans plusieurs des tables jointes (ORA-00918).",
        "A column exists in several of the joined tables (ORA-00918)."),
     _t("Quand deux tables ont une colonne de même nom, il faut dire de quelle table on parle.",
        "When two tables share a column name, you must say which table you mean."),
     _t("Préfixe la colonne par la table ou son alias : c.id plutôt que id.",
        "Prefix the column with its table or alias: c.id rather than id."),
     reveal=("prefix", "préfixe", "alias"))
_add("not_group_by", "group_by", "group",
     _t("Oracle refuse la requête : une colonne affichée n'est pas une expression de regroupement (ORA-00979).",
        "Oracle rejects the query: a displayed column is not a grouping expression (ORA-00979)."),
     _t("Le problème est entre les colonnes du SELECT et celles du GROUP BY.",
        "The problem lies between the SELECT columns and the GROUP BY columns."),
     _t("Dans une requête regroupée, chaque colonne du SELECT (hors fonction d'agrégation) doit figurer dans le GROUP BY.",
        "In a grouped query, every SELECT column outside an aggregate function must appear in GROUP BY."),
     _t("Exemple sur une autre table : SELECT categorie, COUNT(*) FROM produit GROUP BY categorie — categorie est affichée, donc regroupée.",
        "Example on another table: SELECT categorie, COUNT(*) FROM produit GROUP BY categorie — categorie is displayed, so it is grouped."),
     reveal=("group by",))
_add("not_single_group", "group_by", "group",
     _t("Oracle refuse de mélanger une colonne simple et un calcul d'ensemble (ORA-00937).",
        "Oracle refuses to mix a plain column with an aggregate (ORA-00937)."),
     _t("Ta requête calcule une seule ligne (un agrégat) mais affiche aussi une colonne qui varie d'une ligne à l'autre : il manque un regroupement.",
        "Your query computes a single row (an aggregate) but also shows a column that varies per row: grouping is missing."),
     _t("Pour obtenir un résultat par valeur d'une colonne, on regroupe sur cette colonne avec GROUP BY.",
        "To get one result per value of a column, group on that column with GROUP BY."),
     _t("Exemple : SELECT statut, COUNT(*) FROM commande GROUP BY statut donne une ligne par statut.",
        "Example: SELECT statut, COUNT(*) FROM commande GROUP BY statut gives one row per status."),
     reveal=("group by",))
_add("group_fn_not_allowed", "having", "where",
     _t("Oracle refuse une fonction d'agrégation à cet endroit (ORA-00934).",
        "Oracle refuses an aggregate function here (ORA-00934)."),
     _t("Le problème est dans la condition : elle porte sur un calcul de groupe.",
        "The problem is in the condition: it uses a group calculation."),
     _t("WHERE filtre les lignes avant le regroupement ; une condition sur SUM, COUNT, AVG… se place dans HAVING, après GROUP BY.",
        "WHERE filters rows before grouping; a condition on SUM, COUNT, AVG… goes in HAVING, after GROUP BY."),
     reveal=("having",))
_add("date_format", "where", "where",
     _t("Oracle ne parvient pas à lire une date écrite comme texte (ORA-01861).",
        "Oracle cannot read a date written as text (ORA-01861)."),
     _t("Le problème est dans la comparaison avec une date.", "The problem is in the comparison with a date."),
     _t("Une date littérale s'écrit DATE 'AAAA-MM-JJ' ou TO_DATE('01/09/2026', 'DD/MM/YYYY').",
        "A date literal is written DATE 'YYYY-MM-DD' or TO_DATE('01/09/2026', 'DD/MM/YYYY')."),
     reveal=("date '", "to_date"))
_add("type_mismatch", "where", "where",
     _t("Deux valeurs de types différents sont comparées (texte et nombre, par exemple).",
        "Two values of different types are compared (text and number, for example)."),
     _t("Regarde les comparaisons : de quel type est chaque côté ?", "Look at the comparisons: what type is each side?"),
     _t("Un nombre s'écrit sans apostrophes ; un texte avec. Une colonne texte se compare à un texte.",
        "A number is written without quotes; text with quotes. A text column is compared with text."))
_add("subquery_multiple_rows", "subquery", "where",
     _t("La sous-requête renvoie plusieurs lignes là où une seule est attendue (ORA-01427).",
        "The subquery returns several rows where only one is expected (ORA-01427)."),
     _t("Le problème est dans la comparaison avec la sous-requête.", "The problem is in the comparison with the subquery."),
     _t("Avec =, < ou >, la sous-requête doit rendre une seule valeur ; pour plusieurs valeurs, utilise IN.",
        "With =, < or >, the subquery must return a single value; for several values, use IN."),
     reveal=("IN",))

_add("table_alias_as", "select", "from",
     _t("Oracle refuse la requête : elle se termine de façon inattendue (ORA-00933).",
        "Oracle rejects the query: it ends unexpectedly (ORA-00933)."),
     _t("Le problème est dans la clause FROM (ou JOIN), dans la façon de nommer une table.",
        "The problem is in the FROM (or JOIN) clause, in how a table is named."),
     _t("En Oracle, l'alias d'une table suit directement son nom (FROM client c) ; le mot AS n'est permis que pour les alias de colonnes.",
        "In Oracle, a table alias follows the table name directly (FROM client c); AS is only allowed for column aliases."),
     reveal=("AS",))

# ------------------------------------------------------------ semantic findings
_add("hardcoded_values", None, "from",
     _t("Ta requête écrit les valeurs à la main au lieu de les lire dans les tables.",
        "Your query writes the values by hand instead of reading them from the tables."),
     _t("Une solution doit lire les données des tables (clause FROM).", "A solution must read the data from the tables (FROM clause)."),
     _t("Le résultat doit rester juste si les données changent : il faut l'obtenir à partir des tables.",
        "The result must stay correct if the data changes: it must come from the tables."))
_add("wrong_columns", "select", "select",
     _t("Ton résultat n'a pas le bon nombre de colonnes ({n_got_cols} au lieu de {n_expected_cols}).",
        "Your result has the wrong number of columns ({n_got_cols} instead of {n_expected_cols})."),
     _t("Le problème est dans la liste du SELECT : quelles informations l'énoncé demande-t-il ?",
        "The problem is in the SELECT list: which pieces of information does the statement ask for?"),
     _t("Le SELECT doit afficher exactement les informations demandées, une colonne par information.",
        "SELECT must show exactly the requested information, one column per item."))
_add("missing_comma", "select", "select",
     _t("Ton résultat a moins de colonnes que prévu, et l'une d'elles porte un nom inattendu.",
        "Your result has fewer columns than expected, and one has an unexpected name."),
     _t("Regarde la liste du SELECT : deux noms se suivent sans séparateur.",
        "Look at the SELECT list: two names follow each other without a separator."),
     _t("Sans virgule, « nom ville » signifie « la colonne nom, renommée ville ». Les colonnes se séparent par des virgules.",
        "Without a comma, \"nom ville\" means \"column nom, renamed ville\". Columns are separated by commas."),
     reveal=("virgule", "comma"))
_add("null_equality", "nulls", "where",
     _t("Ta condition sur une valeur absente ne retient aucune ligne.",
        "Your condition on a missing value keeps no rows."),
     _t("Le problème est dans la façon de tester l'absence de valeur.", "The problem is how you test for a missing value."),
     _t("NULL n'est égal à rien, pas même à NULL : on teste avec IS NULL ou IS NOT NULL.",
        "NULL equals nothing, not even NULL: test with IS NULL or IS NOT NULL."),
     reveal=("is null", "is not null"))
_add("missing_join_condition", "inner_join", "join",
     _t("Ton résultat a beaucoup trop de lignes : {n_got} au lieu de {n_expected}.",
        "Your result has far too many rows: {n_got} instead of {n_expected}."),
     _t("Le problème est dans la façon dont les tables sont reliées.", "The problem is in how the tables are connected."),
     _t("Sans condition de jointure, chaque ligne d'une table est associée à chaque ligne de l'autre (produit cartésien). La condition relie la clé étrangère à la clé primaire.",
        "Without a join condition, every row of one table is paired with every row of the other (Cartesian product). The condition links the foreign key to the primary key."),
     _t("Exemple : FROM ligne l JOIN produit p ON p.id = l.produit_id.",
        "Example: FROM ligne l JOIN produit p ON p.id = l.produit_id."),
     reveal=("ON", "condition de jointure", "join condition", "clé étrangère", "foreign key"))
_add("partial_key_join", "inner_join", "join",
     _t("Ton résultat a trop de lignes : {n_got} au lieu de {n_expected}. Certaines lignes sont associées à plusieurs lignes de l'autre table.",
        "Your result has too many rows: {n_got} instead of {n_expected}. Some rows are paired with several rows of the other table."),
     _t("Le problème est dans la condition de jointure entre {child} et {parent}.",
        "The problem is in the join condition between {child} and {parent}."),
     _t("Quand la clé de la table référencée est composée de plusieurs colonnes, la condition de jointure doit égaler chacune d'elles ; avec une partie seulement de la clé, chaque ligne est associée à plusieurs lignes.",
        "When the key of the referenced table is made of several columns, the join condition must equate each of them; with only part of the key, each row is paired with several rows."),
     _t("Exemple sur d'autres tables : si vol(compagnie, numero, date_vol) est référencée par reservation, on écrit ON r.compagnie = v.compagnie AND r.numero = v.numero AND r.date_vol = v.date_vol.",
        "Example on other tables: if vol(compagnie, numero, date_vol) is referenced by reservation, write ON r.compagnie = v.compagnie AND r.numero = v.numero AND r.date_vol = v.date_vol."),
     reveal=("no_groupe", "code_session", "clé composée", "composite key"))
_add("needs_outer_join", "outer_join", "join",
     _t("Des lignes attendues manquent : par exemple {missing_example}.",
        "Some expected rows are missing: for example {missing_example}."),
     _t("Le problème est dans le type de jointure : certaines lignes n'ont pas de correspondance dans l'autre table.",
        "The problem is the type of join: some rows have no match in the other table."),
     _t("Une jointure interne ne garde que les lignes qui ont une correspondance ; une jointure externe (LEFT JOIN) garde aussi les autres, avec NULL.",
        "An inner join keeps only rows with a match; an outer join (LEFT JOIN) also keeps the others, with NULL."),
     _t("Exemple : SELECT p.nom, l.quantite FROM produit p LEFT JOIN ligne l ON l.produit_id = p.id garde aussi le produit jamais commandé.",
        "Example: SELECT p.nom, l.quantite FROM produit p LEFT JOIN ligne l ON l.produit_id = p.id also keeps the product never ordered."),
     reveal=("left", "outer", "externe"))
_add("outer_condition_in_where", "outer_join", "where",
     _t("Des lignes attendues manquent : par exemple {missing_example}.",
        "Some expected rows are missing: for example {missing_example}."),
     _t("Ta jointure externe est la bonne, mais une condition placée ailleurs annule son effet.",
        "Your outer join is right, but a condition placed elsewhere cancels its effect."),
     _t("Une condition sur la table « optionnelle » d'un LEFT JOIN placée dans WHERE élimine les lignes complétées par NULL ; placée dans ON, elle ne fait que restreindre les correspondances.",
        "A condition on the optional table of a LEFT JOIN placed in WHERE removes the NULL-padded rows; placed in ON, it only restricts the matches."),
     reveal=("ON", "dans la clause on", "in the on clause"))
_add("count_star_outer", "outer_join", "select",
     _t("Certaines valeurs comptées sont trop grandes : par exemple {extra_example} au lieu de {missing_example}.",
        "Some counts are too large: for example {extra_example} instead of {missing_example}."),
     _t("Le problème est dans ce que tu comptes.", "The problem is in what you count."),
     _t("COUNT(*) compte les lignes, y compris celles complétées par NULL dans une jointure externe ; COUNT(colonne) ne compte que les valeurs non NULL.",
        "COUNT(*) counts rows, including NULL-padded rows of an outer join; COUNT(column) counts only non-NULL values."),
     reveal=("count(",))
_add("missing_group_by", "group_by", "group",
     _t("Ton résultat a {n_got} ligne(s) au lieu de {n_expected} : le calcul est fait sur l'ensemble au lieu d'être fait par groupe.",
        "Your result has {n_got} row(s) instead of {n_expected}: the calculation is done over everything instead of per group."),
     _t("Le problème est dans le regroupement.", "The problem is in the grouping."),
     _t("Pour un résultat « pour chaque … », on regroupe avec GROUP BY sur la colonne qui définit les groupes.",
        "For a \"for each …\" result, group with GROUP BY on the column that defines the groups."),
     _t("Exemple : SELECT statut, COUNT(*) FROM commande GROUP BY statut.",
        "Example: SELECT statut, COUNT(*) FROM commande GROUP BY statut."),
     reveal=("group by",))
_add("wrong_group_by", "group_by", "group",
     _t("Ton résultat n'a pas les bons groupes : {n_got} ligne(s) au lieu de {n_expected}.",
        "Your result does not have the right groups: {n_got} row(s) instead of {n_expected}."),
     _t("Le problème est dans les colonnes du GROUP BY.", "The problem is in the GROUP BY columns."),
     _t("Il y a une ligne par combinaison distincte des colonnes du GROUP BY : regroupe exactement sur ce qui définit « chaque … » dans l'énoncé.",
        "There is one row per distinct combination of the GROUP BY columns: group exactly on what defines \"each …\" in the statement."))
_add("missing_having", "having", "having",
     _t("Ton résultat contient des groupes en trop : par exemple {extra_example}.",
        "Your result contains extra groups: for example {extra_example}."),
     _t("Le problème est dans le filtrage des groupes.", "The problem is in how groups are filtered."),
     _t("Une condition sur un résultat de groupe (SUM, COUNT…) se met dans HAVING, après GROUP BY ; WHERE filtre les lignes avant le regroupement.",
        "A condition on a group result (SUM, COUNT…) goes in HAVING, after GROUP BY; WHERE filters rows before grouping."),
     _t("Exemple : SELECT categorie, COUNT(*) FROM produit GROUP BY categorie HAVING COUNT(*) >= 2.",
        "Example: SELECT categorie, COUNT(*) FROM produit GROUP BY categorie HAVING COUNT(*) >= 2."),
     reveal=("having",))
_add("aggregate_mismatch", "aggregate", "select",
     _t("Les valeurs calculées ne sont pas celles attendues : par exemple {extra_example} au lieu de {missing_example}.",
        "The computed values are not the expected ones: for example {extra_example} instead of {missing_example}."),
     _t("Le problème est dans la fonction de calcul utilisée.", "The problem is in the aggregate function used."),
     _t("COUNT compte, SUM additionne, AVG fait la moyenne, MIN/MAX prennent l'extrême : choisis celle qui correspond à l'énoncé.",
        "COUNT counts, SUM adds, AVG averages, MIN/MAX take the extreme: pick the one the statement asks for."),
     reveal=("sum(", "count(", "avg(", "max(", "min("))
_add("missing_distinct", "distinct", "distinct",
     _t("Ton résultat contient des doublons : {n_got} lignes au lieu de {n_expected}.",
        "Your result contains duplicates: {n_got} rows instead of {n_expected}."),
     _t("Les bonnes valeurs sont là, mais répétées : le problème est dans l'élimination des répétitions.",
        "The right values are there, but repeated: the problem is removing repetitions."),
     _t("SELECT DISTINCT élimine les lignes identiques du résultat.", "SELECT DISTINCT removes identical rows from the result."),
     reveal=("distinct",))
_add("unwanted_distinct", "distinct", "distinct",
     _t("Ton résultat a moins de lignes que prévu ({n_got} au lieu de {n_expected}) : des lignes identiques ont disparu.",
        "Your result has fewer rows than expected ({n_got} instead of {n_expected}): identical rows disappeared."),
     _t("Le problème est dans l'élimination des répétitions.", "The problem is removing repetitions."),
     _t("DISTINCT supprime aussi les répétitions légitimes ; ne l'emploie que si l'énoncé dit « sans répétition ».",
        "DISTINCT also removes legitimate repetitions; use it only when the statement says \"without repetition\"."),
     reveal=("distinct",))
_add("wrong_order", "order", "order",
     _t("Les bonnes lignes sont là, mais pas dans l'ordre demandé.", "The right rows are there, but not in the requested order."),
     _t("Le problème est dans le tri.", "The problem is in the sorting."),
     _t("ORDER BY fixe l'ordre des lignes (ASC par défaut, DESC pour décroissant) ; sans ORDER BY, l'ordre n'est pas garanti. Plusieurs colonnes : la deuxième départage la première.",
        "ORDER BY sets the row order (ASC by default, DESC for descending); without ORDER BY, order is not guaranteed. With several columns, the second breaks ties of the first."),
     reveal=("order by", "desc", "asc"))
_add("literal_case", "where", "where",
     _t("Ta condition ne retient pas les lignes attendues.", "Your condition does not keep the expected rows."),
     _t("Regarde la valeur texte de ta condition et compare-la, lettre par lettre, aux données.",
        "Look at the text value in your condition and compare it, letter by letter, with the data."),
     _t("La comparaison de textes est sensible à la casse : 'montreal' n'est pas 'Montreal'.",
        "Text comparison is case-sensitive: 'montreal' is not 'Montreal'."))
_add("literal_not_in_data", "where", "where",
     _t("Ta condition ne retient pas les lignes attendues : par exemple {missing_example} manque.",
        "Your condition does not keep the expected rows: for example {missing_example} is missing."),
     _t("Regarde la valeur '{literal}' de ta condition : elle n'apparaît nulle part dans la colonne {column}.",
        "Look at the value '{literal}' in your condition: it appears nowhere in the column {column}."),
     _t("Une comparaison de texte doit reprendre exactement une valeur présente dans les données (orthographe, accents, singulier ou pluriel). Pour voir les valeurs : SELECT DISTINCT colonne FROM table.",
        "A text comparison must use exactly a value present in the data (spelling, accents, singular or plural). To see the values: SELECT DISTINCT column FROM table."))
_add("filter_too_loose", "where", "where",
     _t("Ton résultat contient des lignes en trop : par exemple {extra_example}.",
        "Your result contains extra rows: for example {extra_example}."),
     _t("Le problème est dans le filtrage des lignes : une condition manque ou est trop large.",
        "The problem is in row filtering: a condition is missing or too broad."),
     _t("WHERE ne garde que les lignes qui satisfont toutes les conditions liées par AND ; relis l'énoncé pour chaque condition.",
        "WHERE keeps only the rows satisfying all AND-ed conditions; reread the statement for each condition."))
_add("filter_too_strict", "where", "where",
     _t("Des lignes attendues manquent : par exemple {missing_example}.",
        "Some expected rows are missing: for example {missing_example}."),
     _t("Le problème est dans le filtrage : une condition élimine des lignes qui devraient rester.",
        "The problem is in filtering: a condition removes rows that should stay."),
     _t("Vérifie chaque condition de WHERE sur une ligne attendue : bornes incluses (>=, BETWEEN) ou exclues (>), AND ou OR.",
        "Check each WHERE condition against an expected row: bounds included (>=, BETWEEN) or excluded (>), AND or OR."))
_add("wrong_values", None, "select",
     _t("Tu as le bon nombre de lignes, mais certaines valeurs diffèrent : par exemple {extra_example} au lieu de {missing_example}.",
        "You have the right number of rows, but some values differ: for example {extra_example} instead of {missing_example}."),
     _t("Compare une ligne de ton résultat à la ligne attendue correspondante : quelle colonne diffère, et quelle clause la calcule ?",
        "Compare one of your rows with the matching expected row: which column differs, and which clause computes it?"),
     _t("Chaque colonne du résultat vient d'une expression du SELECT, calculée sur les lignes gardées par FROM/WHERE (et groupées par GROUP BY).",
        "Each result column comes from a SELECT expression, computed over the rows kept by FROM/WHERE (and grouped by GROUP BY)."))
_add("result_differs", None, "none",
     _t("Ton résultat ne correspond pas : {n_got} ligne(s) au lieu de {n_expected}.",
        "Your result does not match: {n_got} row(s) instead of {n_expected}."),
     _t("Compare ton résultat et le résultat attendu : lignes en trop, lignes manquantes, ou valeurs différentes ?",
        "Compare your result with the expected one: extra rows, missing rows, or different values?"),
     _t("Construis la requête par étapes : FROM et jointures, puis WHERE, puis GROUP BY/HAVING, puis SELECT et ORDER BY, en exécutant à chaque étape.",
        "Build the query step by step: FROM and joins, then WHERE, then GROUP BY/HAVING, then SELECT and ORDER BY, running it at each step."))

ERROR_TO_FINDING = {
    "syntax": "syntax", "unknown_table": "unknown_table", "unknown_column": "unknown_column",
    "ambiguous_column": "ambiguous_column", "not_group_by": "not_group_by",
    "not_single_group": "not_single_group", "group_fn_not_allowed": "group_fn_not_allowed",
    "date_format": "date_format", "type_mismatch": "type_mismatch",
    "subquery_multiple_rows": "subquery_multiple_rows",
}


def text(spec_field: dict, lang: str, facts: dict) -> str:
    s = spec_field.get(lang) or spec_field.get("fr", "")
    try:
        return s.format(**facts)
    except (KeyError, IndexError):
        return s
