-- PROMPT Creation des tables


DROP TABLE Inscription ;
DROP TABLE GroupeCours ;
DROP TABLE Prealable ;
DROP TABLE Cours ;
DROP TABLE USession ;
DROP TABLE Etudiant ;
DROP TABLE Professeur ;

-- Changement du format de la date 
ALTER SESSION SET NLS_DATE_FORMAT = 'DD/MM/YYYY' ;

-- ========================================
CREATE TABLE Cours
(sigle 		    VARCHAR(7) 	    NOT NULL ,
 titre 		    VARCHAR(50)     NOT NULL ,
 nb_credits 	INTEGER         NOT NULL ,
 
 CONSTRAINT ClePrimaireCours PRIMARY KEY (sigle)
) ;

-- ========================================
CREATE TABLE Prealable
(sigle 		     VARCHAR(7) 	NOT NULL,
 sigle_prealable VARCHAR(7) 	NOT NULL,
 
 CONSTRAINT ClePrimairePrealable PRIMARY KEY 	(sigle,sigle_prealable),
 CONSTRAINT CEsigleRefCours FOREIGN KEY 	(sigle) REFERENCES Cours,
 CONSTRAINT CEsiglePrealableRefCours FOREIGN KEY 	(sigle_prealable) REFERENCES Cours(sigle)
) ;

-- ============================================
CREATE TABLE USession
(
 code_session 	INTEGER		NOT NULL,
 date_debut 	DATE		NOT NULL,
 date_fin 	    DATE		NOT NULL,
 CONSTRAINT ClePrimaireSession PRIMARY KEY (code_session)
) ;

-- =============================================
CREATE TABLE Professeur
(code_professeur		VARCHAR(5)	NOT NULL,
 nom			    VARCHAR(20)	NOT NULL,
 prenom		    VARCHAR(20)	NOT NULL,
 CONSTRAINT ClePrimaireProfesseur PRIMARY KEY 	(code_professeur)
) ;

-- =========================================
CREATE TABLE GroupeCours
(sigle 		        VARCHAR(7) 	NOT NULL,
 no_groupe	        INTEGER		NOT NULL,
 code_session	    INTEGER		NOT NULL,
 max_inscriptions	INTEGER		NOT NULL,
 code_professeur	VARCHAR(5)	NOT NULL,
 
CONSTRAINT ClePrimaireGroupeCours PRIMARY KEY 	(sigle, no_groupe, code_session),
CONSTRAINT CESigleGroupeRefCours FOREIGN KEY 	(sigle) REFERENCES Cours,
CONSTRAINT CECodeSessionRefSession FOREIGN KEY 	(code_session) REFERENCES USession,
CONSTRAINT CEcodeProfRefProfesseur FOREIGN KEY(code_professeur) REFERENCES Professeur 
) ;

-- ==============================================
CREATE TABLE Etudiant
(code_permanent 	VARCHAR(12) 	NOT NULL,
 nom		        VARCHAR(20)	NOT NULL,
 prenom		        VARCHAR(20)	NOT NULL,
 codeProgramme	Number(4),
 CONSTRAINT ClePrimaireEtudiant PRIMARY KEY (code_permanent)
) ;

-- ===================================================
CREATE TABLE Inscription
(code_permanent 	VARCHAR(12) 	NOT NULL,
 sigle 		        VARCHAR(7) 	NOT NULL,
 no_groupe	        INTEGER 	NOT NULL,
 code_session	    INTEGER		NOT NULL,
 date_inscription   DATE		NOT NULL,
 date_abandon	    DATE,
 note		        INTEGER,
 
CONSTRAINT ClePrimaireInscription PRIMARY KEY 	(code_permanent,sigle,no_groupe,code_session),
CONSTRAINT CERefGroupeCours FOREIGN KEY 	(sigle,no_groupe,code_session) REFERENCES GroupeCours,
CONSTRAINT CECodePermamentRefEtudiant FOREIGN KEY (code_permanent) REFERENCES Etudiant
) ;

