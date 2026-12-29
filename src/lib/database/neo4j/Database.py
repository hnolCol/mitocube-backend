
from lib2to3.pgen2 import driver
from typing import List, Dict 

from lib.database.abstract.Database import DatabaseABC 

from lib.database.neo4j.Proteomes import Neo4JProteomes
from lib.database.neo4j.Attributes import Neo4JAttributes
from lib.database.neo4j.AttributeRequests import Neo4JAttributeRequests
from lib.database.neo4j.DepositionRequests import Neo4JDepositionRequests
from lib.database.neo4j.Dataset import Neo4JDataset
from lib.database.neo4j.Submission import Neo4JSubmissionFilter, Neo4JSubmissions, Neo4JSubmissionSummary
from lib.database.neo4j.Meta import Neo4JMetaHandler
from lib.database.neo4j.Users import Neo4JUser
from lib.database.neo4j.Features import Neo4JFeatures
from lib.database.neo4j.Genotypes import Neo4JGenotype
from lib.database.neo4j.News import Neo4JNews
from lib.database.neo4j.Peptides import Neo4JPeptides
from lib.database.neo4j.Precursors import Neo4JPrecursors
from lib.database.neo4j.PTMSites import Neo4JPTMSites
from lib.database.Neo4JDatabase import Neo4JFactory, Neo4JConnection, Neo4JConstructor
from lib.database.neo4j.QC import Neo4JQC
from lib.database.neo4j.Instruments import Neo4JInstruments, Neo4JInstrumentStates
from lib.database.neo4j.Timeline import Neo4JTimeline
from lib.database.neo4j.ResearchGroup import Neo4JResearchGroup
from lib.database.neo4j.Consortium import Neo4JConsortium
from lib.database.neo4j.Collaborations import Neo4JCollaborations
from lib.database.neo4j.Messages import Neo4JMessages
from lib.database.neo4j.Tickets import Neo4JTickets
from lib.database.neo4j.Phenotypes import Neo4JPhenotypes
from lib.database.neo4j.Samples import Neo4JSamples
from lib.database.neo4j.Maintenance import Neo4JMaintenanceProcedure, Neo4JMaintenanceEvent, Neo4JExternalServices
from lib.database.neo4j.Symptoms import Neo4jSymptoms
from lib.database.neo4j.SpareParts import Neo4jSpareParts
from lib.database.neo4j.ConditionApplications import Neo4JConditionApplications
from lib.database.neo4j.Metatext import Neo4JMetaText
from lib.database.neo4j.Cache import Neo4JCache
from lib.database.neo4j.ProteinGroups import Neo4JProteinGroups
from lib.database.neo4j.Proteins import Neo4JProteins
#from lib.database.neo4j.OpenAI import Neo4JOpenAI
from config.models.submissions.submissions import DatasetSubmissionModel
from lib.database.neo4j.Annotations import Neo4JAnnotations, Neo4JAnnotationGroups
from lib.database.neo4j.Diseases import Neo4jDiseases
from lib.database.neo4j.Variants import Neo4jVariants
from lib.database.neo4j.PhenotypeAssociation import Neo4jPhenotypeAssociations
from lib.database.neo4j.Crosslink import Neo4jCrosslinks
from lib.database.neo4j.external_resource import Neo4jExternalResources
from lib.database.neo4j.Protocols import Neo4JProtocols
from lib.database.neo4j.Procedures import Neo4JModularProcedures
from lib.database.neo4j.Policy import Neo4JPolicy
from lib.database.neo4j.Impressum import Neo4JImpressum
from lib.database.neo4j.Plates import Neo4JPlates
from lib.database.neo4j.PATs import Neo4JPATs
from lib.database.neo4j.Sequences import Neo4JSequences
from lib.database.neo4j.SampleProcessingStates import Neo4JSampleProcessingStates
from lib.database.neo4j.States import Neo4JStates
from lib.database.neo4j.Modifications import Neo4JModifications
from lib.database.neo4j.Notifications import Neo4JNotificationEmails
import pandas as pd 
class MCNeo4JDatabase(DatabaseABC):
    
    
    def __init__(self):
        
        self.connection = Neo4JConnection()
        self._driver = self.connection.driver
        self.factory = Neo4JFactory(driver=self.connection.driver)
        self.constructor = Neo4JConstructor(driver=self.connection.driver)
        self.attributes = Neo4JAttributes(driver=self.connection.driver)
        self.attribute_requests = Neo4JAttributeRequests(driver=self.connection.driver, attributes=self.attributes)
        self.proteins = Neo4JProteins(driver = self.connection.driver)
        self.condition_applications = Neo4JConditionApplications(driver=self.connection.driver, attributes=self.attributes, proteins=self.proteins)
        self.meta = Neo4JMetaHandler(driver=self.connection.driver, attributes=self.attributes)
        self.datasets = Neo4JDataset(driver=self.connection.driver, meta=self.meta)
        
        self.users = Neo4JUser(driver=self.connection.driver)
        self.research_groups = Neo4JResearchGroup(driver = self.connection.driver)
        self.consortiums = Neo4JConsortium(driver = self.connection.driver)
        self.collaborations = Neo4JCollaborations(driver = self.connection.driver)
        self.messages = Neo4JMessages(driver = self.connection.driver)
        self.tickets = Neo4JTickets(driver = self.connection.driver)
        self.submission_filter = Neo4JSubmissionFilter(driver=self.connection.driver, users=self.users, research_groups=self.research_groups, consortiums=self.consortiums)
        self.features = Neo4JFeatures(driver=self.connection.driver)
        self.genotypes = Neo4JGenotype(driver=self.connection.driver, condition_applications=self.condition_applications)
        self.proteomes = Neo4JProteomes(driver = self.connection.driver, features=self.features)
        self.submissions = Neo4JSubmissions(driver = self.connection.driver, meta=self.meta, proteomes = self.proteomes, condition_applications=self.condition_applications)
        self.deposition_requests = Neo4JDepositionRequests(driver=self.connection.driver, submissions=self.submissions)
        self.news = Neo4JNews(driver=self.connection.driver)
        self.notification_emails = Neo4JNotificationEmails(driver=self.connection.driver)
        self.policy = Neo4JPolicy(driver=self.connection.driver)
        self.impressum = Neo4JImpressum(driver=self.connection.driver)
        self.qc = Neo4JQC(driver = self.connection.driver)
        self.protein_groups = Neo4JProteinGroups(driver = self.connection.driver)
        self.submission_summary = Neo4JSubmissionSummary(driver = self.connection.driver, meta=self.meta, attributes=self.attributes)
        self.instruments = Neo4JInstruments(driver=self.connection.driver)
        self.instrument_states = Neo4JInstrumentStates(driver = self.connection.driver)
        self.timeline = Neo4JTimeline(driver=self.connection.driver)
        
        self.phenotypes = Neo4JPhenotypes(driver = self.connection.driver)
        self.annotations = Neo4JAnnotations(driver=self.connection.driver)
        self.annotation_groups = Neo4JAnnotationGroups(driver=self.connection.driver)
        self.samples = Neo4JSamples(driver=self.connection.driver, condition_applications=self.condition_applications, annotations=self.annotations, genotypes=self.genotypes)
        self.peptides = Neo4JPeptides(driver = self.connection.driver, samples=self.samples)
        self.precursors = Neo4JPrecursors(driver = self.connection.driver, samples=self.samples)
        self.ptm_sites = Neo4JPTMSites(driver = self.connection.driver, samples=self.samples, protein_groups=self.protein_groups, precursors=self.precursors)
        self.datasets._ptm_sites = self.ptm_sites
        self.maintenance_procedures = Neo4JMaintenanceProcedure(driver=self.connection.driver)
        self.maintenance_events = Neo4JMaintenanceEvent(driver = self.connection.driver)
        self.external_service = Neo4JExternalServices(driver=self.connection.driver)
        self.symptoms = Neo4jSymptoms(driver=self.connection.driver)
        self.spareparts = Neo4jSpareParts(driver=self.connection.driver)
        self.annotations = Neo4JAnnotations(driver=self.connection.driver)
        self.annotation_groups = Neo4JAnnotationGroups(driver=self.connection.driver)
        self.diseases = Neo4jDiseases(driver=self.connection.driver)
        self.variants = Neo4jVariants(driver=self.connection.driver)
        self.phenotype_associations = Neo4jPhenotypeAssociations(driver=self.connection.driver, condition_applications=self.condition_applications, genotypes=self.genotypes)
        self.crosslinks = Neo4jCrosslinks(driver=self.connection.driver)
        self.external_resources = Neo4jExternalResources(driver=self.connection.driver, crosslinks=self.crosslinks,
                                                         condition_applications=self.condition_applications)
        
        self.metatexts = Neo4JMetaText(driver=self.connection.driver)
        self.plates = Neo4JPlates(driver=self.connection.driver, condition_applications=self.condition_applications)
        
        self.cache = Neo4JCache()
        #self.openai = Neo4JOpenAI(driver = self.connection.driver)
        self.protocols = Neo4JProtocols(driver = self.connection.driver)
        self.modular_procedures = Neo4JModularProcedures(driver = self.connection.driver, condition_applications = self.condition_applications)
        self.pats = Neo4JPATs(driver = self.connection.driver)
        self.sequences = Neo4JSequences(driver = self.connection.driver)
        self.sample_processing_states = Neo4JSampleProcessingStates(driver = self.connection.driver)
        self.states = Neo4JStates(driver = self.connection.driver)
        self.modifications = Neo4JModifications(driver = self.connection.driver, attributes = self.attributes)
        #checks if all is correctly defined 
        self.__create_fulltext_search()
        super(MCNeo4JDatabase, self).__init__()

    def health_check(self) -> bool:
        """Cheap connectivity probe for startup health checks.

        Opens the underlying driver on first call (the Database.DB() proxy is
        lazy) and runs a trivial query so a broken connection surfaces at
        startup instead of on the first user request.
        """
        self._driver.verify_connectivity()
        self._driver.execute_query(query_="RETURN 1", routing_="r", database_="neo4j")
        return True

    
        #self.constructor.set_up_units()
        #self.constructor.set_up_attributes()
        #self.constructor._add_

    def health_check(self) -> bool:
        """Cheap connectivity probe for startup health checks.

        Opens the underlying driver on first call (the Database.DB() proxy is
        lazy) and runs a trivial query so a broken connection surfaces at
        startup instead of on the first user request.
        """
        self._driver.verify_connectivity()
        self._driver.execute_query(query_="RETURN 1", routing_="r", database_="neo4j")
        return True
    def __create_fulltext_search(self):
        """Creates the fulltext search index for the database. 
        This includes submission and research aim fulltext search, as well as metatext
        """
        query = """
            CREATE FULLTEXT INDEX submission_researchaim_metatext_search IF NOT EXISTS 
            FOR (n:Submission|ResearchAim|MetaText)
            ON EACH [n.title, n.text];
            """
        self._driver.execute_query(query_=query, routing_="w", database_="neo4j")
               
    
    def get_feature_data(self, tag : str) -> List[Dict]:
        """Returns the feature (protein) data
        by its tag.

        Parameters
        ----------
        tag : str
            The feature tag 

        Returns
        -------
        List[Dict]
            The data 
            TODO: Define model on how the data should be returned ! 
        """
        
        
    
        

DB = MCNeo4JDatabase()
